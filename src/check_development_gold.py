"""Bind draft answers to existing prompts and check specified evidence, not semantics."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from model_answer_checks import prompt_observations
from incident_model_view import load_review_directory


def check(repo, draft_path):
    repo = Path(repo).resolve()
    raw = Path(draft_path).read_bytes()
    draft = json.loads(raw)
    results = []
    for example in draft['examples']:
        path = repo / example['prompt_file']
        if path.is_symlink() or not path.resolve().is_relative_to(repo):
            raise ValueError('Запрос вне репозитория')
        prompt = path.read_bytes()
        review = path.parent
        record = json.loads((review / 'preparation.json').read_text(encoding='utf-8'))
        digest = hashlib.sha256(prompt).hexdigest()
        if record['incident_id'] != example['incident_id'] or record['prompt_sha256'] != digest:
            raise ValueError('Запрос не соответствует preparation.json')
        view = load_review_directory(review, example['incident_id'])
        if view['status'] != 'available':
            raise ValueError(f"{example['case_id']}: проверка снимка не пройдена: {view['status']}")
        observations = prompt_observations(prompt.decode('utf-8'))
        by_id = {row['id']: row for row in observations}
        if len(by_id) != len(observations):
            raise ValueError('Повторяющиеся идентификаторы наблюдений')
        checks = []
        for expected in example['evidence_checks']:
            if 'http_status' in expected:
                obs = by_id[expected['ref']]
                if (obs.get('http_status') != expected['http_status'] or
                        urlsplit(obs.get('url', '')).path != expected['path']):
                    raise ValueError(f"{example['case_id']}: не совпадает HTTP-наблюдение {expected['ref']}")
                checks.append({'ref': expected['ref'], 'path': expected['path'],
                               'http_status': expected['http_status'], 'status': 'matched'})
            else:
                quote = expected['required_substring']
                for ref in expected['refs']:
                    text = by_id[ref].get('text', '')
                    start = text.find(quote)
                    if start < 0:
                        raise ValueError(f"{example['case_id']}: цитата не найдена в {ref}")
                    checks.append({'ref': ref, 'quote': quote, 'start_char': start,
                        'end_char': start + len(quote), 'offset_basis': 'observation_text_in_prompt',
                        'status': 'matched'})
        results.append({'case_id': example['case_id'], 'incident_id': example['incident_id'],
            'prompt_file': example['prompt_file'], 'prompt_sha256': digest,
            'answer_sha256': hashlib.sha256(example['answer'].encode('utf-8')).hexdigest(),
            'source_sha256': record['source_sha256'], 'checks': checks,
            'human_approved': False, 'semantic_review': 'pending'})
    return {'schema': 1, 'created_at': datetime.now(timezone.utc).isoformat(),
        'draft_sha256': hashlib.sha256(raw).hexdigest(), 'examples': results,
        'scope': 'Проверены снимки, указанные маршруты, HTTP-коды и наличие цитат. '
                 'Не проверена обоснованность каждого утверждения эталона. '
                 'Исходные материалы и статусы ручного одобрения не изменены.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--draft', type=Path, default=Path('DEVELOPMENT_GOLD_DRAFT.json'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = check(Path(__file__).resolve().parents[1], args.draft)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    for row in report['examples']:
        print(f"{row['case_id']}: проверено опорных фактов — {len(row['checks'])}; снимок и хеш запроса совпадают")
    print('Содержательная оценка: ожидает проверки человеком.')
    print('Сохранено:', args.output)

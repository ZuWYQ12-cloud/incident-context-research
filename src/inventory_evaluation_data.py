"""Read-only inventory of research artifacts; no generation or dataset assignment."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

KNOWN_DEV = {'2af2c6c90b8148b083db70298e36743f': 'C01',
             'd960815dcd5641eca13be85f354050ad': 'C03',
             '8634c685114846ae82ed4f1b66697e08': 'context-comparison'}


def kind(path):
    name = path.name
    if name == 'answer.txt': return 'model_answer'
    if name == 'human-assessment.json': return 'human_assessment'
    if name == 'preparation.json': return 'prepared_context'
    if name == 'metadata.json' and (path.parent / 'answer.txt').is_file(): return 'generation_metadata'
    if name == 'input.json' or name.endswith('-sources.json'): return 'input_candidate'
    if name == 'manifest.json': return 'capture_manifest'
    if name == 'run-plan.json' or name.startswith('run-plan-'): return 'run_plan'
    if name.startswith('prompt') and path.suffix == '.txt': return 'prompt'
    return None


def inventory(repo):
    rows = []
    warnings = []
    def walk(root):
        for path in sorted(root.iterdir()):
            if path.is_symlink():
                warnings.append('Пропущена ссылка: ' + path.relative_to(repo).as_posix())
                continue
            if path.is_dir():
                if path.name not in ('archives', '__pycache__', '.git'):
                    yield from walk(path)
            elif path.is_file():
                yield path
    for folder in ('experiments', 'results'):
        root = repo / folder
        if not root.is_dir():
            warnings.append('Нет каталога: ' + folder)
            continue
        for path in walk(root):
            category = kind(path)
            if category is None: continue
            rel = path.relative_to(repo).as_posix()
            row = {'path': rel, 'kind': category, 'bytes': path.stat().st_size,
                   'partition': 'unassigned', 'origin_review': 'required'}
            try:
                h = hashlib.sha256()
                with path.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        h.update(chunk)
                row['sha256'] = h.hexdigest()
                if category == 'generation_metadata':
                    if path.stat().st_size > 1024 * 1024:
                        raise ValueError('Слишком большой metadata.json')
                    data = json.loads(path.read_text(encoding='utf-8'))
                    row['generation'] = {key: data.get(key) for key in
                        ('model', 'revision', 'seed', 'input_tokens', 'output_tokens', 'token_limit_reached')}
            except (OSError, ValueError, AttributeError) as exc:
                row['error'] = str(exc)
            for identifier, label in KNOWN_DEV.items():
                if identifier in path.parts:
                    row.update(known_development_case=label, held_out_eligible=False)
                    break
            if 'evidence' in path.parts or 'failed-attempts' in path.parts:
                row['copy_or_failed_attempt'] = True
            rows.append(row)
    by_hash = defaultdict(list)
    for row in rows:
        if 'sha256' in row:
            by_hash[row['sha256']].append(row['path'])
    return {'schema': 1, 'created_at': datetime.now(timezone.utc).isoformat(),
        'counts_by_kind': dict(Counter(row['kind'] for row in rows)), 'artifacts': rows,
        'exact_duplicate_groups': [paths for paths in by_hash.values() if len(paths) > 1],
        'warnings': warnings,
        'limitations': [
            'Количество файлов не равно количеству независимых инцидентов.',
            'Снимки evidence, повторные прогоны и неудачные попытки требуют объединения по происхождению.',
            'Хеши выявляют только побайтовые совпадения, а не близкие сценарии или утечку между выборками.',
            'Отсутствие метки known_development_case не означает независимость или пригодность для теста.',
            'Тексты ответов, журналов и комментариев оценщика в инвентаризацию не включены.',
            'Файлы нестандартных имён могут быть пропущены. Наличие файла не подтверждает его корректность.']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    report = inventory(repo)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print('Файлов:', len(report['artifacts']))
    for category, count in sorted(report['counts_by_kind'].items()):
        print(f'{category}: {count}')
    print('Групп точных дубликатов:', len(report['exact_duplicate_groups']))
    print('Ошибок чтения:', sum('error' in row for row in report['artifacts']))
    print('Предупреждений:', len(report['warnings']))
    print('Сохранено:', args.output)

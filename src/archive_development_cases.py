"""Archive completed development cases, without the notification database or secrets config."""
import argparse
import hashlib
import json
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from incident_model_view import load_model_review

CASES = {'C01': '2af2c6c90b8148b083db70298e36743f',
         'C03': 'd960815dcd5641eca13be85f354050ad',
         'C04': '2d193c89c6504c60bd97f433b73cab45'}


def write_archive(output, files, record):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    record = {**record, 'files_sha256': {name: hashlib.sha256(data).hexdigest()
                                       for name, data in files.items()}}
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr('archive-manifest.json', json.dumps(record, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(output) as archive:
        for name, expected in record['files_sha256'].items():
            if hashlib.sha256(archive.read(name)).hexdigest() != expected:
                raise ValueError('Контрольная сумма архива не совпадает: ' + name)
    return record


def archive_cases(repo, output):
    repo = Path(repo).resolve()
    files = {}
    for case, identifier in CASES.items():
        root = repo / 'results/raw/monitor-incidents' / identifier
        if not root.is_dir() or root.is_symlink():
            raise ValueError('Нет папки инцидента: ' + str(root))
        for path in sorted(root.rglob('*')):
            if path.is_symlink():
                raise ValueError('Символическая ссылка в материалах: ' + str(path))
            if path.is_file():
                files[f'{case}/{identifier}/{path.relative_to(root).as_posix()}'] = path.read_bytes()
    # Validate exactly the captured bytes, not a potentially changing original.
    summaries = []
    with tempfile.TemporaryDirectory() as temporary:
        for name, data in files.items():
            target = Path(temporary) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        for case, identifier in CASES.items():
            view = load_model_review(Path(temporary) / case / identifier, identifier)
            if view['status'] != 'available':
                raise ValueError(f'{case}: ответ не прошёл проверку: {view}')
            assessment = view['assessment']
            summaries.append({'case': case, 'incident_id': identifier,
                'model': view['model'], 'seed': view['seed'],
                'output_tokens': view['output_tokens'],
                'token_limit_reached': view['token_limit_reached'],
                'assessment_status': assessment['status'],
                'verdict': assessment.get('verdict'),
                'automatic_checks_at_archive': view['automatic_checks']})
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, check=True,
                            capture_output=True, text=True).stdout.strip()
    # Archive the checker code too: derived warnings can change between versions.
    for name in ('archive_development_cases.py', 'incident_model_view.py',
                 'model_answer_checks.py', 'model_assessment.py'):
        files['archive-tools/' + name] = Path(__file__).with_name(name).read_bytes()
    record = write_archive(output, files, {'schema': 1,
        'created_at': datetime.now(timezone.utc).isoformat(), 'repository_head': commit,
        'cases': summaries,
        'scope': 'Случаи разработки, не независимая оценка эффективности. '
                 'Архив материалов инцидентов; база мониторинга и очередь VK не включены. '
                 'Текущие автозамечания не заменяют исходные ответы и ручные оценки.'})
    for row in summaries:
        print(f"{row['case']}: ответ={row['output_tokens']} токенов; оценка={row['assessment_status']}; вердикт={row['verdict']}")
    print('Архив:', output)
    print('Проверено файлов:', len(record['files_sha256']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    archive_cases(Path(__file__).resolve().parents[1], args.output)

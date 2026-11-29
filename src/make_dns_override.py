"""Create a private Compose override changing only DATABASE_URL's hostname."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit


def change_host(url):
    parts = urlsplit(url)
    if parts.scheme != 'postgresql' or parts.hostname != 'db' or parts.port != 5432:
        raise ValueError('Неожиданный исходный адрес БД; изменение отменено')
    userinfo, separator, _ = parts.netloc.rpartition('@')
    if not separator:
        raise ValueError('Ожидалась строка подключения с учётными данными')
    return urlunsplit((parts.scheme, userinfo + '@db-unresolvable.invalid:5432',
                      parts.path, parts.query, parts.fragment))


def main():
    result = subprocess.run(['docker', 'compose', '-f', 'stand/compose.yaml',
        '-f', 'stand/compose.eval-auth.yaml', 'config', '--format', 'json'],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise ValueError('Не удалось прочитать конфигурацию Compose')
    config = json.loads(result.stdout)
    url = config['services']['api']['environment']['DATABASE_URL']
    changed = change_host(url)
    # Compose interpolates dollar signs even in JSON; escape literal values.
    override = {'services': {'api': {'environment': {'DATABASE_URL': changed.replace('$', '$$')}}}}
    target = Path(sys.argv[1])
    if target.is_symlink():
        raise ValueError('Ссылка вместо временного файла')
    os.chmod(target, 0o600)
    target.write_text(json.dumps(override), encoding='utf-8')
    print('Временный адрес БД: db-unresolvable.invalid; остальные части URL сохранены.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Never echo config, subprocess output or exceptions containing credentials.
        raise SystemExit('Подготовка адреса не выполнена. Конфигурация API не изменена.')

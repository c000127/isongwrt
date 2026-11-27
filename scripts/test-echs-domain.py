#!/usr/bin/env python3
"""Regression checks for the domain-only publisher."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
script = root / 'scripts/update-echs-domain.py'
baseline_doc = json.loads((root / 'rules/echsdirect.json').read_text(encoding='utf-8'))
synthetic_lines = []
for rule in baseline_doc['rules']:
    for item in rule.get('domain', []):
        synthetic_lines.append(item)
    for item in rule.get('domain_suffix', []):
        synthetic_lines.append(item if item.startswith('.') else f'+.{item}')
synthetic_lines.append('+.codex-added-regression.example')
synthetic_source = '\n'.join(synthetic_lines) + '\n'
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    (work / 'rules').mkdir()
    for name in ('echsdirect.json', 'echsdirect.srs'):
        shutil.copy(root / 'rules' / name, work / 'rules' / name)
    input_file = work / 'domain.list'
    env = dict(os.environ, DOMAIN_FILE=str(input_file))
    env.pop('ALLOWED_REMOVALS', None)
    def run(text):
        input_file.write_text(text, encoding='utf-8')
        return subprocess.run([sys.executable, str(script)], cwd=work, env=env, capture_output=True, text=True)
    res = run(synthetic_source)
    assert res.returncode == 0, f'valid synthetic superset rejected: {res.stderr}'
    outputs = {p.name: p.read_bytes() for p in (work / 'rules').iterdir()}
    res2 = run(synthetic_source)
    assert res2.returncode == 0, f'repeat rejected: {res2.stderr}'
    assert outputs == {p.name: p.read_bytes() for p in (work / 'rules').iterdir()}, 'not reproducible'
    baseline = json.loads((work / 'rules/echsdirect.json').read_text(encoding='utf-8'))
    baseline['rules'].append({'domain': ['codex-removal-guard.example']})
    (work / 'rules/echsdirect.json').write_text(json.dumps(baseline), encoding='utf-8')
    res_rm = run(synthetic_source)
    assert res_rm.returncode != 0 and 'codex-removal-guard.example' in res_rm.stderr, 'removed domain accepted or unnamed'
    assert run(synthetic_source + '\nnot a valid domain!\n').returncode != 0, 'invalid domain accepted'
    assert not (work / 'rules/echsdirectip.srs').exists(), 'IP artifact generated'
print('Domain-only regressions passed')

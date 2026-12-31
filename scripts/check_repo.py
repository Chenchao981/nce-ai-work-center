"""Portable tests. No installed profiles, credentials or real records needed."""
import subprocess
import sys
import tomllib
from pathlib import Path
import yaml
from profiles import ROOT, FILES, DOCS, validate_workflow

def run(folder, *args):
    subprocess.run([sys.executable,'-B','-X','utf8',*args],cwd=ROOT/folder,check=True)

def main():
    for rel in FILES+DOCS:
        text=(ROOT/'codex'/rel).read_text(encoding='utf-8')
        if not text.strip():
            raise ValueError(rel)
        if rel=='全局增补.md':
            validate_workflow(text)
        if rel.endswith('.toml'):
            agent=tomllib.loads(text)
            if agent['name']!=Path(rel).stem or not agent['developer_instructions']:
                raise ValueError(rel)
        if rel.endswith('SKILL.md'):
            info=yaml.safe_load(text.split('---',2)[1])
            if info['name']!=Path(rel).parent.name or not info['description']:
                raise ValueError(rel)
        if rel.endswith('.yaml'):
            if not yaml.safe_load(text)['interface']['display_name']:
                raise ValueError(rel)
    print('Validated 5 roles, 8 skills and 2 workflow templates.',flush=True)
    tests=['Installation.test_questions','Installation.test_score']
    tests += ['Offline.test_'+name for name in ['wrong_lot','reorder_and_loss','fee','w105','balance','timing','margin','cli']]
    run('04-工具','-m','unittest','-v',*['verify.'+i for i in tests])
    run('07-记忆中心/tests','-m','unittest','-v','test_acceptance','test_safety.Tests','test_candidates',
        'test_conflicts','test_pairs','test_regression','test_drafts','test_auto_check','test_experts','test_knowledge','test_registry','test_learning','test_diagnostics','test_observation_review')

if __name__=='__main__':
    main()

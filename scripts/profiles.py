"""Capture only the five installed roles, eight skills and two routing documents."""
import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
TEMPLATES = ROOT/'codex'
ROLES = 'business architect developer qa advisor'.split()
SKILLS = 'architecture cost decision delivery memory reconcile requirements team'.split()
FILES = [f'agents/nce_{n}.toml' for n in ROLES]+[
    f'skills/nce-{s}/{f}' for s in SKILLS for f in ('SKILL.md','agents/openai.yaml')]
DOCS = ['全局增补.md','协作.md']

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['capture','check','render'])
    p.add_argument('--cost-dir',type=Path,default=ROOT.parent/'新洁能成本计算逻辑')
    args=p.parse_args()
    capture=args.command!='render'
    pairs=[(str(HOME),'{{CODEX_HOME}}'),(str(ROOT),'{{WORK_CENTER}}'),
           (str(args.cost_dir.resolve()),'{{COST_DIR}}')]
    batch={}
    for rel in FILES+DOCS:
        portable=TEMPLATES/rel
        live=HOME/rel if rel in FILES else ROOT/'02-流程'/rel
        src=live if capture else portable
        if src.is_symlink() or not src.is_file():
            raise SystemExit(f'缺少预期的常规文件 {src}')
        text=src.read_text(encoding='utf-8-sig')
        for path,key in pairs:
            text=text.replace(path,key) if capture else text.replace(key,path)
        if capture and ('\\users\\' in text.casefold() or str(Path.home()) in text):
            raise SystemExit(f'模板含个人目录，拒绝导出 {rel}')
        if args.command=='check':
            if not portable.exists() or portable.read_text(encoding='utf-8')!=text:
                raise SystemExit(f'配置与模板不一致 {rel}')
            continue
        dest=portable if capture else ROOT/'build'/'profiles'/rel
        if dest.is_symlink() or (not capture and dest.exists()):
            raise SystemExit(f'拒绝覆盖目标 {dest}')
        batch[dest]=text
    for dest,text in batch.items():
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(text,encoding='utf-8',newline='\n')
    print(args.command, len(FILES)+len(DOCS),'files')

if __name__=='__main__':
    main()

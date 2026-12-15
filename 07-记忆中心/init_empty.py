"""Initialize a fresh checkout without production data or any preexisting memory."""
from memory import Store, DB, integrity

if __name__ == "__main__":
    if DB.exists() or DB.is_symlink() or any(DB.parent.glob(DB.name+"-*")):
        raise SystemExit("检测到已有记忆库或伴随文件。未进行初始化。")
    if any((DB.parent/'备份').rglob('*.db')) or any((DB.parent/name).exists() for name in ('candidates.db','regression.db','case_drafts.db','experts.db')):
        raise SystemExit("检测到备份，请先核实是否需要恢复。")
    store = Store(DB)
    print(integrity(DB))
    print("已创建空库和初始快照", store.backup())

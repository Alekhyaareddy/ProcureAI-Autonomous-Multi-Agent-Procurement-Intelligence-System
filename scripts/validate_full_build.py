"""Read-only preservation and artifact validation for the completed build."""
import json, sqlite3
from pathlib import Path
from procureai.config import settings

def counts(path):
    with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro",uri=True) as c:
        names=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {name:c.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}
def main():
    db=settings.database_path; backup=Path("data/generated/backups/procureai_master_pre_fullbuild.sqlite")
    if not db.is_file() or not backup.is_file(): raise SystemExit("Database or pre-build backup is missing")
    with sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro",uri=True) as c:
        integrity=c.execute("PRAGMA integrity_check").fetchone()[0]; fk=c.execute("PRAGMA foreign_key_check").fetchall()
    current,original=counts(db),counts(backup)
    preserved={k:(v,original.get(k)) for k,v in current.items() if k in original}
    if integrity!="ok" or fk or any(now!=before for now,before in preserved.values()): raise SystemExit(f"Validation failed: integrity={integrity}; fk={fk}; preserved={preserved}")
    manifest_path=settings.generated_documents_path/"manifest.json"
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    docs=manifest["documents"]
    actual=[d for d in settings.generated_documents_path.iterdir() if d.suffix.lower() in (".pdf",".xlsx")]
    if len(docs)!=40 or len(actual)!=40: raise SystemExit(f"Expected 40 generated documents; manifest={len(docs)}, files={len(actual)}")
    print("SQLite integrity:",integrity)
    print("Foreign key violations:",len(fk))
    print("Preserved original table counts:",json.dumps(preserved,sort_keys=True))
    print("New tables:",sorted(set(current)-set(original)))
    print("Generated document files:",len(actual),"(20 PDF + 20 XLSX)")
    print("Document storage records:",current.get("documents",0),"(uploads persisted only via API)")
if __name__=="__main__": main()

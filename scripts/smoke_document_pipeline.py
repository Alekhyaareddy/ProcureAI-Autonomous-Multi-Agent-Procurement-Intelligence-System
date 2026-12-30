"""Local integration smoke check for generated quote documents (no DB writes)."""
import json
from pathlib import Path
import tempfile

from procureai.config import settings
from procureai.documents.agent import DocumentIntelligenceAgent
from procureai.documents.ingestion import DocumentIngestor

def main():
    base = settings.generated_documents_path
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="procureai-smoke-") as tmp:
        storage = Path(tmp)
        ingestor = DocumentIngestor(storage)
        agent = DocumentIntelligenceAgent(settings.database_path, storage)
        totals = {"complete": 0, "needs_review": 0, "failed": 0}
        for item in manifest["documents"]:
            path = base / item["filename"]
            media = "application/pdf" if path.suffix == ".pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            with path.open("rb") as stream:
                metadata = ingestor.ingest(stream, path.name, media, synthetic=True)
            result = agent.extract(metadata)
            totals[result.status] = totals.get(result.status, 0) + 1
            print(f"{path.name}: {result.status}; lines={len(result.quotation.lines) if result.quotation else 0}; issues={len(result.issues)}")
            if path.suffix == ".xlsx" and result.issues:
                print("  first workbook findings:", "; ".join(issue.message for issue in result.issues[:3]))
        print("Totals:", totals)

if __name__ == "__main__":
    main()

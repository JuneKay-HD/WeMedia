import argparse
from pathlib import Path

from app import models  # noqa: F401
from app.core.database import SessionLocal, create_db_and_tables
from app.schemas.knowledge import KnowledgeDocumentCreate
from app.services.knowledge import KnowledgeService

SUPPORTED_SUFFIXES = {".md", ".txt", ".json"}
DEFAULT_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Embed files into the MVP knowledge base")
    parser.add_argument("--path", type=Path, required=True, help="File or directory to ingest")
    parser.add_argument(
        "--workspace-id",
        default=DEFAULT_WORKSPACE_ID,
        help="Workspace the documents belong to (default: default workspace)",
    )
    return parser.parse_args()


def iter_files(path: Path):
    if path.is_file():
        if path.suffix.lower() in SUPPORTED_SUFFIXES:
            yield path
        return
    for file_path in sorted(path.rglob("*")):
        if file_path.is_file() and file_path.suffix.lower() in SUPPORTED_SUFFIXES:
            yield file_path


def main() -> int:
    args = parse_args()
    source_path = args.path.resolve()
    if not source_path.exists():
        raise SystemExit(f"Knowledge path does not exist: {source_path}")
    files = list(iter_files(source_path))
    if not files:
        print("No supported .md, .txt, or .json files found.")
        return 0

    create_db_and_tables()
    total_chunks = 0
    source_root = source_path if source_path.is_dir() else source_path.parent
    with SessionLocal() as session:
        service = KnowledgeService(session, workspace_id=args.workspace_id)
        for file_path in files:
            result = service.ingest(
                KnowledgeDocumentCreate(
                    title=file_path.stem,
                    source=file_path.relative_to(source_root).as_posix(),
                    content=file_path.read_text(encoding="utf-8"),
                    metadata={"suffix": file_path.suffix.lower()},
                )
            )
            total_chunks += result["chunk_count"]
            print(f"Ingested {file_path.name}: {result['chunk_count']} chunks")
    print(f"Completed: {len(files)} documents, {total_chunks} chunks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

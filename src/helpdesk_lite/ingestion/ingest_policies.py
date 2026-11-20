from pathlib import Path
import yaml
import re
from urllib.parse import quote

import os
from dotenv import load_dotenv
from langchain_openai import AzureOpenAIEmbeddings
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document
from langchain_postgres import PGVector


POLICIES_DIR = (
    Path(__file__).resolve().parent.parent
    / "starter-data"
    / "policies"
)


def load_policies() -> list[Document]:
    documents = []

    for file_path in sorted(POLICIES_DIR.glob("*.md")):
        loader = TextLoader(str(file_path), encoding="utf-8")
        loaded_docs = loader.load()

        for doc in loaded_docs:
            text = doc.page_content

            parts = text.split("---", 2)

            if len(parts) != 3:
                raise ValueError(
                    f"Invalid YAML front matter: {file_path.name}"
                )

            metadata = yaml.safe_load(parts[1])
            content = parts[2].strip()

            metadata["effective_date"] = str(
                metadata["effective_date"]
            )
            metadata["source"] = file_path.name

            documents.append(
                Document(
                    page_content=content,
                    metadata=metadata,
                )
            )

    return documents


def split_policies(documents: list[Document]) -> list[Document]:
    chunks = []

    rule_pattern = re.compile(
        r"^\d+\.\s+\*\*([^*]+)\*\*\s+(.+)$"
    )

    for doc in documents:

        intro = doc.page_content.split("## Rules", 1)[0].strip()

        if intro:
            metadata = doc.metadata.copy()
            metadata["section"] = "introduction"

            chunks.append(
                Document(
                    page_content=intro,
                    metadata=metadata,
                )
            )

        for line in doc.page_content.splitlines():

            match = rule_pattern.match(line.strip())

            if not match:
                continue

            rule_id = match.group(1)
            rule_text = match.group(2)

            metadata = doc.metadata.copy()
            metadata["rule_id"] = rule_id
            metadata["section"] = "rule"

            chunks.append(
                Document(
                    page_content=(
                        f"{doc.metadata['title']}\n"
                        f"{rule_id}: {rule_text}"
                    ),
                    metadata=metadata,
                )
            )

    return chunks


def get_embeddings() -> AzureOpenAIEmbeddings:
    load_dotenv()

    embeddings = AzureOpenAIEmbeddings(
        azure_endpoint=os.environ["AZURE_EMBEDDING_ENDPOINT"],
        api_key=os.environ["AZURE_EMBEDDING_API_KEY"],
        api_version=os.environ["OPENAI_API_VERSION"],
        azure_deployment=os.environ["AZURE_OPENAI_EMBEDDING_DEPLOYMENT"],
    )

    return embeddings


def get_vector_store(embeddings: AzureOpenAIEmbeddings) -> PGVector:
    load_dotenv()

    user = os.environ["POSTGRES_USER"]
    password = quote(os.environ["POSTGRES_PASSWORD"], safe="")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.environ["POSTGRES_PORT"]
    database = os.environ["POSTGRES_DB"]

    connection = (
        f"postgresql+psycopg://{user}:{password}"
        f"@{host}:{port}/{database}"
    )

    vector_store = PGVector(
        embeddings=embeddings,
        collection_name="helpdesk_policies",
        connection=connection,
        use_jsonb=True,
    )

    return vector_store


def get_chunk_id(chunk: Document) -> str:
    metadata = chunk.metadata

    prefix = f"{metadata['doc_id']}:v{metadata['version']}"

    if metadata["section"] == "introduction":
        return f"{prefix}:introduction"

    return f"{prefix}:{metadata['rule_id']}"


def ingest_policies() -> None:
    documents = load_policies()
    chunks = split_policies(documents)

    ids = [get_chunk_id(chunk) for chunk in chunks]

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate chunk IDs detected")

    embeddings = get_embeddings()
    vector_store = get_vector_store(embeddings)

    batch_size = 50

    for start in range(0, len(chunks), batch_size):
        end = start + batch_size

        batch_chunks = chunks[start:end]
        batch_ids = ids[start:end]

        vector_store.add_documents(
            documents=batch_chunks,
            ids=batch_ids,
        )



if __name__ == "__main__":
    ingest_policies()
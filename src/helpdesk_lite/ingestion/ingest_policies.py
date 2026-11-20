"""Ingest HelpDesk Lite policy documents into PostgreSQL using PGVector.

This module loads Markdown policies, extracts YAML metadata, and splits each
policy into an introduction and individual rule chunks. It generates embeddings
with Azure OpenAI and stores the chunks with their metadata in PGVector.
Stable chunk IDs allow existing records to be updated when ingestion is rerun,
and batches limit the number of chunks processed at once.
"""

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


# Locate the Markdown policy files relative to this script, regardless of the working directory.
POLICIES_DIR = (
    Path(__file__).resolve().parent.parent
    / "starter-data"
    / "policies"
)


# Read policy files and separate their YAML metadata from their Markdown content.
def load_policies() -> list[Document]:
    documents = []

    # Process every Markdown file in a predictable filename order.
    for file_path in sorted(POLICIES_DIR.glob("*.md")):
        # TextLoader reads the full file into LangChain Document objects.
        loader = TextLoader(str(file_path), encoding="utf-8")
        loaded_docs = loader.load()

        for doc in loaded_docs:
            text = doc.page_content

            # Split YAML front matter (between --- markers) from the policy body.
            parts = text.split("---", 2)

            # Fail early if the expected front-matter structure is missing.
            if len(parts) != 3:
                raise ValueError(
                    f"Invalid YAML front matter: {file_path.name}"
                )

            # Parse policy attributes (e.g., ID, version, status) from YAML.
            metadata = yaml.safe_load(parts[1])
            content = parts[2].strip()

            # Store the date as text so metadata can be serialized consistently.
            metadata["effective_date"] = str(
                metadata["effective_date"]
            )
            # Preserve the source filename for traceability and citations.
            metadata["source"] = file_path.name

            # Keep only the Markdown body as searchable content; attach its metadata.
            documents.append(
                Document(
                    page_content=content,
                    metadata=metadata,
                )
            )

    return documents


# Create a separate searchable chunk for each introduction and numbered rule.
def split_policies(documents: list[Document]) -> list[Document]:
    chunks = []

    # Match numbered Markdown rules, capturing the bold rule ID and rule text.
    rule_pattern = re.compile(
        r"^\d+\.\s+\*\*([^*]+)\*\*\s+(.+)$"
    )

    for doc in documents:

        # The text before the Rules heading provides policy-level context.
        intro = doc.page_content.split("## Rules", 1)[0].strip()

        if intro:
            # Copy metadata so chunk-specific fields do not modify the source document.
            metadata = doc.metadata.copy()
            metadata["section"] = "introduction"

            chunks.append(
                Document(
                    page_content=intro,
                    metadata=metadata,
                )
            )

        # Inspect lines individually to identify numbered rules.
        for line in doc.page_content.splitlines():

            # Skip headings, blank lines, and anything not matching the rule format.
            match = rule_pattern.match(line.strip())

            if not match:
                continue

            # Capture the rule identifier and its description separately.
            rule_id = match.group(1)
            rule_text = match.group(2)

            metadata = doc.metadata.copy()
            # Tag each rule chunk for precise retrieval and source attribution.
            metadata["rule_id"] = rule_id
            metadata["section"] = "rule"

            chunks.append(
                Document(
                    # Include the policy title so the rule has context when retrieved alone.
                    page_content=(
                        f"{doc.metadata['title']}\n"
                        f"{rule_id}: {rule_text}"
                    ),
                    metadata=metadata,
                )
            )

    return chunks


# Configure the Azure embedding model used to vectorize policy chunks.
def get_embeddings() -> AzureOpenAIEmbeddings:
    load_dotenv()

    # Read Azure credentials and deployment settings from environment variables.
    embeddings = AzureOpenAIEmbeddings(
        azure_endpoint=os.environ["AZURE_EMBEDDING_ENDPOINT"],
        api_key=os.environ["AZURE_EMBEDDING_API_KEY"],
        api_version=os.environ["OPENAI_API_VERSION"],
        azure_deployment=os.environ["AZURE_OPENAI_EMBEDDING_DEPLOYMENT"],
    )

    return embeddings


# Connect LangChain to the PostgreSQL/pgvector policy collection.
def get_vector_store(embeddings: AzureOpenAIEmbeddings) -> PGVector:
    load_dotenv()

    # Read database settings; URL-encode the password for a valid connection URI.
    user = os.environ["POSTGRES_USER"]
    password = quote(os.environ["POSTGRES_PASSWORD"], safe="")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.environ["POSTGRES_PORT"]
    database = os.environ["POSTGRES_DB"]

    # Build the SQLAlchemy-compatible connection string using the psycopg driver.
    connection = (
        f"postgresql+psycopg://{user}:{password}"
        f"@{host}:{port}/{database}"
    )

    # Store embeddings in a named collection and metadata in JSONB format.
    vector_store = PGVector(
        embeddings=embeddings,
        collection_name="helpdesk_policies",
        connection=connection,
        use_jsonb=True,
    )

    return vector_store


# Generate a stable ID from the policy, version, and section/rule identifier.
def get_chunk_id(chunk: Document) -> str:
    metadata = chunk.metadata

    # Include the version so different revisions have distinct IDs.
    prefix = f"{metadata['doc_id']}:v{metadata['version']}"

    # Introduction chunks have no rule ID; rule chunks use their own identifier.
    if metadata["section"] == "introduction":
        return f"{prefix}:introduction"

    return f"{prefix}:{metadata['rule_id']}"


# Run the full pipeline: load, split, embed, and save all policy chunks.
def ingest_policies() -> None:
    documents = load_policies()
    chunks = split_policies(documents)

    # Stable IDs let PGVector update matching entries on repeated ingestion.
    ids = [get_chunk_id(chunk) for chunk in chunks]

    # Reject duplicate IDs before sending any documents to the database.
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate chunk IDs detected")

    embeddings = get_embeddings()
    vector_store = get_vector_store(embeddings)

    # Insert in manageable batches instead of sending all chunks at once.
    batch_size = 50

    for start in range(0, len(chunks), batch_size):
        end = start + batch_size

        # Slice the same range from documents and IDs to keep them aligned.
        batch_chunks = chunks[start:end]
        batch_ids = ids[start:end]

        # Generate embeddings and upsert this batch into the policy collection.
        vector_store.add_documents(
            documents=batch_chunks,
            ids=batch_ids,
        )



# Execute ingestion only when this file is run directly, not when imported.
if __name__ == "__main__":
    ingest_policies()
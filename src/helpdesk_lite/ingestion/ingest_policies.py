from pathlib import Path
import yaml
import re

from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document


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



if __name__ == "__main__":
    documents = load_policies()
    chunks = split_policies(documents)

    print(f"Loaded {len(documents)} policies")
    print(f"Created {len(chunks)} chunks")

    # print("\nFirst chunk:")
    # print(chunks[458].page_content)
    # print(chunks[458].metadata)

    # print("\nPOL-002 v2.0 rule R09:")
    # for chunk in chunks:
    #     if chunk.metadata["rule_id"] == "POL-002-v2.0-R09":
    #         print(chunk.page_content)
    #         print(chunk.metadata)
    #         break

    print(
        "Introduction chunks:",
        sum(1 for c in chunks if c.metadata["section"] == "introduction")
    )

    print(
        "Rule chunks:",
        sum(1 for c in chunks if c.metadata["section"] == "rule")
    )
from typing import List, Dict, Any
from datetime import datetime

from loguru import logger
from langchain_core.documents import Document

from workflows.core.settings import config_settings
from workflows.core.vector_db.weaviate_utils.weaviate_client import db_connection
from workflows.core.vector_db.models import PushToDatabaseResponseDto
from workflows.core.vector_db.sanitization import sanitize_index_name, sanitize_namespace


async def handle_weaviate_data_push(
        texts: List[Document],
        metadata: List[Dict[str, Any]],
        index_name: str,
        namespace: str,
        drop_status: bool = config_settings.DELETE_NAMESPACE_STATUS,
) -> PushToDatabaseResponseDto:
    logger.info(f"Starting data push to Weaviate index: {index_name}, namespace: {namespace}")
    try:
        sanitized_index_name = sanitize_index_name(index_name, db_type="weaviate")
        sanitized_namespace = sanitize_namespace(namespace, db_type="weaviate")

        manager = db_connection.manager

        if drop_status:
            logger.info(f"Attempting to delete existing namespace: {namespace} from index: {index_name}")
            manager.delete_partition(sanitized_index_name, sanitized_namespace)

        manager.create_collection(sanitized_index_name)

        for doc in texts:
            if doc.metadata is None:
                doc.metadata = {}
            doc.metadata.setdefault("namespace", sanitized_namespace)

        try:
            result = manager.ingest_documents(
                documents=texts,
                index_name=sanitized_index_name,
                namespace=sanitized_namespace,
                file_name=metadata[0].get("file_name") if metadata else None,
            )

            logger.info(f"Successfully stored {len(texts)} documents")

            return PushToDatabaseResponseDto(
                status=True,
                document_ids=[],
                index=index_name,
                namespace=namespace,
                timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            )

        except Exception as e:
            error_msg = f"Document storage error: {str(e)}"
            logger.error(error_msg)
            return PushToDatabaseResponseDto(
                status=False,
                index=index_name,
                namespace=namespace,
                timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                error=error_msg
            )

    except Exception as e:
        error_msg = f"Data push operation failed: {str(e)}"
        logger.error(error_msg)
        return PushToDatabaseResponseDto(
            status=False,
            index=index_name,
            namespace=namespace,
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            error=error_msg
        )


async def validate_weaviate_namespace_and_index(
    index_name: str,
    namespace: str,
) -> bool:
    if not index_name or not namespace:
        logger.error("Index name or namespace cannot be empty")
        return False

    try:
        logger.info(f"Validating index '{index_name}' and namespace '{namespace}' in Weaviate.")

        manager = db_connection.manager

        if not manager.validate_collection(index_name):
            logger.debug(f"Collection '{index_name}' does not exist in Weaviate.")
            return False

        if not manager.validate_partition_name(
            partition_name=namespace,
            index_name=index_name
        ):
            logger.debug(f"Namespace '{namespace}' does not exist in index '{index_name}'.")
            return False

        logger.info(f"Namespace '{namespace}' exists in index '{index_name}'.")
        return True

    except Exception as e:
        logger.error(f"Error validating index and namespace: {str(e)}")
        return False

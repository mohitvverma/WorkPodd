import time
import weaviate
import atexit

from loguru import logger
from typing import Any, Dict, List, Optional, Sequence

from weaviate.config import AdditionalConfig
from weaviate.exceptions import WeaviateConnectionError
from weaviate.collections.classes.config import Vectorizers
from weaviate.classes.query import Filter

from langchain_core.documents import Document
from langchain_weaviate.vectorstores import WeaviateVectorStore

from workflows.core.settings import config_settings
from workflows.core.llm import get_embeddings_model
from workflows.core.handler import retry_with_custom_backoff
from workflows.core.vector_db.models import ConnectionResponseDto, ClientResponseDto
from workflows.core.vector_db.sanitization import sanitize_index_name, sanitize_namespace


class WeaviateConnectionManager:
    def __init__(self) -> None:
        self.weaviate_client: Optional[weaviate.WeaviateClient] = None
        self.additional_config = AdditionalConfig()
        atexit.register(self.close)

    def sanitize_collection_name(self, name: str) -> str:
        return sanitize_index_name(name, db_type="weaviate")

    def get_embeddings(self):
        embeddings = get_embeddings_model(model_key="EMBEDDING_MODEL_NAME")
        if embeddings is None:
            raise RuntimeError("Embedding model is not configured")
        return embeddings

    def get_vectorstore(self, index_name: str, namespace: str) -> WeaviateVectorStore:
        client = self.get_client()
        embeddings = self.get_embeddings()
        sanitized_index = self.sanitize_collection_name(index_name)

        return WeaviateVectorStore(
            client=client,
            index_name=sanitized_index,
            embedding=embeddings,
            use_multi_tenancy=config_settings.WEAVIATE_MULTI_TENANCY_STATUS,
            text_key=config_settings.WEAVIATE_TEXT_KEY,
        )

    def validate_collection(self, collection_name: str) -> bool:
        try:
            if not self.weaviate_client:
                self.connect()

            sanitized_name = self.sanitize_collection_name(collection_name)
            exists = self.weaviate_client.collections.exists(sanitized_name)
            logger.debug(f"Collection {sanitized_name} {'exists' if exists else 'does not exist'}")
            return exists

        except Exception as e:
            logger.error(f"Error validating collection {collection_name}: {str(e)}")
            raise

    def create_collection(self, collection_name: str) -> bool:
        try:
            if not self.weaviate_client:
                self.connect()

            if self.validate_collection(collection_name):
                logger.info(f"Collection {collection_name} already exists")
                return True

            sanitized_name = self.sanitize_collection_name(collection_name)

            self.weaviate_client.collections.create(
                name=sanitized_name,
                multi_tenancy_config={
                    "enabled": config_settings.WEAVIATE_MULTI_TENANCY_STATUS,
                    "autoTenantCreation": True,
                    "autoTenantActivation": True
                },
                vectorizer_config={
                    "vectorizer": Vectorizers.NONE
                }
            )

            exists = self.validate_collection(collection_name)
            if exists:
                logger.info(f"Collection {collection_name} created successfully")
                return True
            else:
                logger.error(f"Failed to create collection {collection_name}")
                return False

        except Exception as e:
            logger.error(f"Error creating collection {collection_name}: {str(e)}")
            raise

    def get_client(self) -> weaviate.WeaviateClient:
        if not self.weaviate_client:
            self.connect()
        return self.weaviate_client

    def connect(self) -> ClientResponseDto:
        try:
            connection_type = config_settings.WEAVIATE_VECTOR_DATABASE_SERVICE_TYPE.lower()

            if connection_type == "local":
                self.weaviate_client = weaviate.connect_to_local(
                    host=config_settings.WEAVIATE_HOST,
                    port=config_settings.WEAVIATE_HOST_PORT,
                    grpc_port=config_settings.WEAVIATE_GRPC_PORT,
                    additional_config=self.additional_config
                )
            elif connection_type == "online":
                self.weaviate_client = weaviate.connect_to_weaviate_cloud(
                    cluster_url=config_settings.WEAVIATE_CLUSTER_URL,
                    auth_credentials=config_settings.WEAVIATE_AUTH_CREDENTIALS,
                    additional_config=self.additional_config
                )
            else:
                raise ValueError(f"Unsupported connection type: {connection_type}")

            logger.info(f"Successfully connected to {connection_type} Weaviate instance")
            return ClientResponseDto(status_code=True, client=self.weaviate_client)

        except WeaviateConnectionError as e:
            logger.error(f"Weaviate connection error: {str(e)}")
            raise

        except Exception as e:
            logger.error(f"Unexpected error during connection: {str(e)}")
            raise

    def close(self) -> None:
        if self.weaviate_client:
            try:
                self.weaviate_client.close()
                self.weaviate_client = None
                logger.debug("Weaviate connection closed successfully")
            except Exception as e:
                logger.error(f"Error closing Weaviate connection: {str(e)}")
            finally:
                self.weaviate_client = None

    def get_partition_names(self, index_name: str) -> List[str]:
        try:
            sanitized_name = self.sanitize_collection_name(index_name)

            if self.validate_collection(index_name):
                tenants = self.weaviate_client.collections.get(sanitized_name).tenants.get()
                return list(tenants.keys())
            return []
        except Exception as e:
            logger.error(f"Error getting partition names: {str(e)}")
            raise

    def validate_partition_name(self, partition_name: str, index_name: str) -> bool:
        try:
            sanitized_name = self.sanitize_collection_name(index_name)
            sanitized_partition = sanitize_namespace(partition_name, db_type="weaviate")

            if not self.validate_collection(index_name):
                return False

            return self.weaviate_client.collections.get(sanitized_name).tenants.exists(sanitized_partition)
        except Exception as e:
            logger.error(f"Error validating partition {partition_name}: {str(e)}")
            raise

    def delete_partition(self, index_name: str, partition_name: str) -> bool:
        try:
            sanitized_name = self.sanitize_collection_name(index_name)
            sanitized_partition = sanitize_namespace(partition_name, db_type="weaviate")

            if not self.validate_partition_name(sanitized_partition, index_name):
                logger.warning(f"Partition {partition_name} does not exist")
                return False

            self.weaviate_client.collections.get(sanitized_name).tenants.remove(sanitized_partition)

            exists = self.validate_partition_name(sanitized_partition, index_name)
            if not exists:
                logger.info(f"Partition {partition_name} deleted successfully")
                return True
            else:
                logger.error(f"Failed to delete partition {partition_name}")
                return False

        except Exception as e:
            logger.error(f"Error deleting partition {partition_name}: {str(e)}")
            raise

    def delete_index_collection(self, index_name: str) -> bool:
        try:
            sanitized_name = self.sanitize_collection_name(index_name)

            if not self.validate_collection(index_name):
                logger.warning(f"Collection {index_name} does not exist")
                return False

            self.weaviate_client.collections.delete(sanitized_name)
            logger.info(f"Collection {index_name} deleted successfully")

            if self.validate_collection(index_name):
                logger.error(f"Failed to delete collection {index_name}")
                return False
            return True

        except Exception as e:
            logger.error(f"Error deleting collection {index_name}: {str(e)}")
            raise

    def delete_partition_data(self, index_name: str, partition_name: str) -> bool:
        try:
            sanitized_name = self.sanitize_collection_name(index_name)
            sanitized_partition = sanitize_namespace(partition_name, db_type="weaviate")

            if not self.validate_partition_name(sanitized_partition, index_name):
                logger.warning(f"Partition {partition_name} does not exist")
                return False

            collection = self.weaviate_client.collections.get(sanitized_name)
            collection.data.delete_many(
                where=Filter.by_property("id").like("*"),
                tenant=sanitized_partition
            )

            logger.info(f"All data in partition {partition_name} deleted successfully")
            return True

        except Exception as e:
            logger.error(f"Error deleting data in partition {partition_name}: {str(e)}")
            raise

    def handle_partition_update(
            self,
            index_name: str,
            partition_name: str,
            delete_existing: bool = False
    ) -> bool:
        try:
            if not self.validate_collection(index_name):
                logger.error(f"Collection {index_name} does not exist")
                return False

            if delete_existing:
                return self.delete_partition(index_name, partition_name)
            else:
                return self.delete_partition_data(index_name, partition_name)

        except Exception as e:
            logger.error(f"Error in partition update handling: {str(e)}")
            raise

    @retry_with_custom_backoff(
        max_retries=config_settings.BEDROCK_MAX_RETRY_ATTEMPTS,
        initial_delay=config_settings.BEDROCK_RETRY_BASE_DELAY_SEC,
        backoff_factor=2.0,
        max_delay=10.0,
    )
    def ingest_documents(
            self,
            documents: Sequence[Document],
            index_name: str,
            namespace: str,
            file_name: Optional[str],
    ) -> Dict[str, Any]:
        if not documents:
            return {"vector_count": 0, "message": "No documents provided"}

        sanitized_index = self.sanitize_collection_name(index_name)
        sanitized_namespace = sanitize_namespace(namespace, db_type="weaviate")
        client = self.get_client()
        embeddings = self.get_embeddings()

        timestamp_ms = int(time.time() * 1000)
        for doc in documents:
            if doc.metadata is None:
                doc.metadata = {}
            doc.metadata.setdefault("namespace", sanitized_namespace)
            doc.metadata.setdefault("file_name", file_name)
            doc.metadata.setdefault("ingestion_datetime", timestamp_ms)

        try:
            WeaviateVectorStore.from_documents(
                documents=list(documents),
                embedding=embeddings,
                client=client,
                index_name=sanitized_index,
                tenant=sanitized_namespace,
                text_key=config_settings.WEAVIATE_TEXT_KEY,
                by_text=False,
                use_multi_tenancy=config_settings.WEAVIATE_MULTI_TENANCY_STATUS
            )

            logger.info(f"Ingested {len(documents)} documents into collection {sanitized_index}")
            return {"vector_count": len(documents), "index": sanitized_index, "namespace": sanitized_namespace}

        except Exception as exc:
            logger.error(f"Weaviate ingest failed: {exc}")
            return {"error": str(exc), "vector_count": 0}

    async def hybrid_search(
            self,
            query: str,
            index_name: str,
            namespace: Optional[str],
            top_k: int,
            metadata_filters: Optional[Dict[str, Any]] = None,
    ) -> List[Document]:
        if not query:
            return []

        sanitized_namespace = sanitize_namespace(
            namespace or config_settings.DEFAULT_NAMESPACE,
            db_type="weaviate"
        )

        vectorstore = self.get_vectorstore(index_name, sanitized_namespace)

        search_params = {
            "query": query,
            "k": top_k,
            "tenant": sanitized_namespace,
            "alpha": config_settings.WEAVIATE_HYPERPARAMETER_HYBRID_SEARCH,
        }

        if metadata_filters and "file_name" in metadata_filters:
            search_params["filters"] = Filter.by_property(
                config_settings.WEAVIATE_FILTER_RESULTS_PARAMETER
            ).equal(metadata_filters["file_name"])

        try:
            results = await vectorstore.asimilarity_search_with_relevance_scores(**search_params)

            documents: List[Document] = []
            for doc, score in results:
                doc.metadata["score"] = score
                documents.append(doc)

            logger.debug(f"Weaviate hybrid search returned {len(documents)} documents")
            return documents

        except Exception as exc:
            logger.error(f"Weaviate search failed: {exc}")
            return []

    def delete_by_filename(self, index_name: str, namespace: str, file_name: str) -> int:
        sanitized_index = self.sanitize_collection_name(index_name)
        sanitized_namespace = sanitize_namespace(namespace, db_type="weaviate")
        client = self.get_client()

        try:
            collection = client.collections.get(sanitized_index)
            result = collection.data.delete_many(
                where=Filter.by_property("file_name").equal(file_name),
                tenant=sanitized_namespace
            )
            deleted = result.successful if hasattr(result, 'successful') else 0
            logger.info(f"Deleted {deleted} documents for file {file_name} in namespace {namespace}")
            return deleted

        except Exception as exc:
            logger.error(f"Failed to delete documents for {file_name}: {exc}")
            return 0


class DatabaseConnection:
    class_instance = None

    def __new__(cls):
        if cls.class_instance is None:
            cls.class_instance = super().__new__(cls)
            cls.class_instance.manager = WeaviateConnectionManager()
        return cls.class_instance

    def initialize(self) -> ConnectionResponseDto:
        try:
            connection_response = self.manager.connect()

            return ConnectionResponseDto(
                status=connection_response.status_code,
                client=connection_response.client,
                manager=self.class_instance.manager,
                message="Connection established successfully" if connection_response.status_code else "Connection failed"
            )

        except WeaviateConnectionError as e:
            logger.error(f"Weaviate connection error: {str(e)}")
            return ConnectionResponseDto(
                status=False,
                client=None,
                manager=None,
                message=f"Connection error: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error during initialization: {str(e)}")
            return ConnectionResponseDto(
                status=False,
                client=None,
                manager=None,
                message="Internal connection error occurred"
            )

    def cleanup(self):
        if hasattr(self, 'manager'):
            self.manager.close()


db_connection = DatabaseConnection()
manager_client = None


def initialize_weaviate():
    global manager_client
    if manager_client is None:
        manager_client = db_connection.initialize()
    return manager_client

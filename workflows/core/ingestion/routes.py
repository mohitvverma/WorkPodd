import asyncio
import os
from pathlib import Path
from fastapi import APIRouter, HTTPException

from typing import List, Union

from workflows.core.models import ProcessStatusEnum
from workflows.core.ingestion.utils import load_file_push_to_db
from workflows.core.ingestion.models import IngestionRequestDto, IngestionResponseDto


router = APIRouter(prefix="/ingestion", tags=["ingestion"])


@router.post(
    "/ingest",
    response_model=
    Union[
        IngestionResponseDto,
        List[IngestionResponseDto]
    ])
async def ingest_doc(
        request: Union[IngestionRequestDto, List[IngestionRequestDto]]
) -> Union[IngestionResponseDto, List[IngestionResponseDto]]:
    try:
        requests: List[IngestionRequestDto] = request if isinstance(request, list) else [request]

        initial_responses: List[IngestionResponseDto] = [
            IngestionResponseDto(
                request_id=req.request_id,
                file_name=req.file_name,
                status=ProcessStatusEnum.PROCESSING,
            )
            for req in requests
        ]

        result = await load_file_push_to_db(requests if isinstance(request, list) else requests[0])

        if isinstance(request, list):
            if not isinstance(result, list):
                result = [result]

            merged: List[IngestionResponseDto] = []
            for idx, res in enumerate(result):
                try:
                    if isinstance(res, IngestionResponseDto):
                        merged.append(res)
                    else:
                        merged.append(
                            IngestionResponseDto(
                                request_id=initial_responses[idx].request_id,
                                file_name=initial_responses[idx].file_name,
                                status=ProcessStatusEnum.FAILED,
                                error_detail="Invalid response payload"
                            )
                        )
                except Exception as e:
                    merged.append(
                        IngestionResponseDto(
                            request_id=initial_responses[idx].request_id,
                            file_name=initial_responses[idx].file_name,
                            status=ProcessStatusEnum.FAILED,
                            error_detail=str(e),
                        )
                    )
            return merged
        else:
            if isinstance(result, IngestionResponseDto):
                return result
            # Coerce non-conforming result
            return IngestionResponseDto(
                request_id=initial_responses[0].request_id,
                file_name=initial_responses[0].file_name,
                status=ProcessStatusEnum.FAILED,
                error_detail="Invalid response payload",
            )

    except HTTPException:
        raise

    except Exception as exc:
        if not isinstance(request, list):
            return IngestionResponseDto(
                request_id=getattr(request, "request_id", None),
                file_name=getattr(request, "file_name", None),
                status=ProcessStatusEnum.FAILED,
                error_detail=str(exc),
            )
        failed_list: List[IngestionResponseDto] = [
            IngestionResponseDto(
                request_id=getattr(req, "request_id", None),
                file_name=getattr(req, "file_name", None),
                status=ProcessStatusEnum.FAILED,
                error_detail=str(exc),
            )
            for req in request
        ]
        return failed_list


if __name__ == "__main__":
    project_root = Path(__file__).parent.parent.parent.parent.resolve()
    transcripts_folder = os.environ.get(
        "TRANSCRIPTS_FOLDER",
        str(project_root / "transcripts")
    )
    namespaces = os.environ.get("INGESTION_NAMESPACES", "default").split(",")

    if not Path(transcripts_folder).exists():
        print(f"Transcripts folder not found: {transcripts_folder}")
        print("Please set TRANSCRIPTS_FOLDER environment variable or create the folder.")
        exit(1)

    transcript_files = [f for f in os.listdir(transcripts_folder) if f.endswith('.txt')]
    all_requests = []

    for namespace in namespaces:
        for transcript_file in transcript_files:
            file_path = str(Path(transcripts_folder) / transcript_file)
            request = IngestionRequestDto(
                pre_signed_url=file_path,
                file_name=transcript_file,
                file_type="txt",
                namespace_name=namespace.strip(),
            )
            all_requests.append(request)

    asyncio.run(ingest_doc(all_requests))

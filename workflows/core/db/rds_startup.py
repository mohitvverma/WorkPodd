"""
RDS auto-start: checks whether the configured RDS instance is running before the
service connects. Called from run.py before any workflows imports trigger db init.
Reads configuration directly from environment to avoid circular import.
"""

import os
import time
import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv
from loguru import logger

load_dotenv()


def ensure_rds_instance_available() -> bool:
    instance_id = os.environ.get("RDS_INSTANCE_IDENTIFIER", "")
    if not instance_id:
        logger.debug("RDS_INSTANCE_IDENTIFIER not set, skipping RDS startup check")
        return True

    region = os.environ.get("AWS_REGION_NAME", "us-east-1")
    aws_key = os.environ.get("AWS_ACCESS_KEY_ID", "")
    aws_secret = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
    timeout = int(os.environ.get("RDS_STARTUP_TIMEOUT_SECONDS", 600))
    poll_interval = int(os.environ.get("RDS_STARTUP_POLL_INTERVAL_SECONDS", 15))

    try:
        rds = boto3.client(
            "rds",
            region_name=region,
            aws_access_key_id=aws_key,
            aws_secret_access_key=aws_secret,
        )

        response = rds.describe_db_instances(DBInstanceIdentifier=instance_id)
        instance = response["DBInstances"][0]
        status = instance["DBInstanceStatus"]

        logger.info(f"RDS instance '{instance_id}' current status: {status}")

        if status == "available":
            logger.info(f"RDS instance '{instance_id}' is already available")
            return True

        if status == "stopped":
            logger.info(f"RDS instance '{instance_id}' is stopped — starting it now...")
            rds.start_db_instance(DBInstanceIdentifier=instance_id)
            logger.info(f"Start command sent for '{instance_id}', waiting for it to become available...")
        elif status in ("starting", "rebooting", "backing-up", "modifying"):
            logger.info(f"RDS instance '{instance_id}' is in transitional state '{status}', waiting...")
        else:
            logger.warning(
                f"RDS instance '{instance_id}' is in unexpected state '{status}'. "
                f"Proceeding anyway — connection will fail if unavailable."
            )
            return True

        elapsed = 0
        current_status = status
        while elapsed < timeout:
            time.sleep(poll_interval)
            elapsed += poll_interval

            response = rds.describe_db_instances(DBInstanceIdentifier=instance_id)
            current_status = response["DBInstances"][0]["DBInstanceStatus"]
            logger.info(
                f"RDS instance '{instance_id}' status: {current_status} "
                f"(waited {elapsed}s / {timeout}s)"
            )

            if current_status == "available":
                logger.success(f"RDS instance '{instance_id}' is now available (took {elapsed}s)")
                return True

        logger.error(
            f"RDS instance '{instance_id}' did not become available within {timeout}s. "
            f"Last status: {current_status}"
        )
        return False

    except ClientError as e:
        error_code = e.response["Error"]["Code"]
        if error_code == "DBInstanceNotFound":
            logger.error(f"RDS instance '{instance_id}' not found in region '{region}'")
        else:
            logger.error(f"AWS error checking RDS instance '{instance_id}': {e}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error checking RDS instance '{instance_id}': {e}")
        return False

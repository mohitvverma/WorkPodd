from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from loguru import logger
from pymongo.errors import DuplicateKeyError

from workflows.auth.db import (
    create_user,
    email_exists,
    get_user_by_username,
    username_exists,
)
from workflows.auth.models import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserInDB,
    UserResponse,
)
from workflows.auth.utils import create_access_token, hash_password, verify_password
from workflows.core.settings import config_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(request: RegisterRequest) -> UserResponse:
    """Register a new user account.

    - Username must be unique, 3-50 chars, alphanumeric/underscore/dot/hyphen.
    - Password is stored as a bcrypt hash (never in plain text).
    - Email is optional but must be unique if provided.
    """
    if len(request.password) < config_settings.AUTH_PASSWORD_MIN_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Password must be at least {config_settings.AUTH_PASSWORD_MIN_LENGTH} characters.",
        )

    if await username_exists(request.username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken.",
        )

    if request.email and await email_exists(request.email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email address is already registered.",
        )

    user = UserInDB(
        username=request.username,
        hashed_password=hash_password(request.password),
        email=request.email,
        is_active=True,
        created_at=datetime.utcnow(),
    )

    try:
        await create_user(user)
    except DuplicateKeyError:
        # Race-condition guard
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already taken.",
        )

    logger.info(f"[AUTH] New user registered: username='{user.username}'")
    return UserResponse(
        username=user.username,
        email=user.email,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post("/token", response_model=TokenResponse)
async def login(request: LoginRequest) -> TokenResponse:
    """Authenticate and receive a JWT bearer token.

    Pass the returned ``access_token`` as the ``auth_token`` query parameter
    when connecting to the WebSocket:

        ws://host/workflows/stream?auth_token=<access_token>
    """
    user = await get_user_by_username(request.username)

    # Use a generic message to avoid username enumeration
    invalid_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid username or password.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if user is None or not verify_password(request.password, user.hashed_password):
        logger.warning(f"[AUTH] Failed login attempt for username='{request.username}'")
        raise invalid_exc

    if not user.is_active:
        logger.warning(f"[AUTH] Login attempt for deactivated account username='{request.username}'")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated. Contact an administrator.",
        )

    token = create_access_token(user.username)
    expire_seconds = config_settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60
    logger.info(f"[AUTH] Token issued for username='{user.username}'")
    return TokenResponse(access_token=token, expires_in=expire_seconds)

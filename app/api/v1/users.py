"""
User CRUD operations

app/api/v1/users.py

"""
import asyncio
import re
import json
from bson.json_util import dumps
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, HTTPException, Depends, status, Query, BackgroundTasks
from enum import Enum
from bson import ObjectId
from datetime import datetime
from app.models.base import PyObjectId
from app.services import guest_safe as _guest_safe
from app.models.user import StandardUser, ArtistUser, AdvertiserUser, AdminUser, UserType
from app.core.database import get_database
from app.core.disposable_email import ensure_not_disposable_email
from app.services.video_deletion import delete_spaces_file_if_unused, soft_delete_video
from app.services.scheduled_publisher import PUBLISHING, SCHEDULED
from app.core.security import get_password_hash, create_verification_token
from app.api.deps import get_current_active_user, get_current_user, oauth2_scheme_optional
from app.api.v1.auth import predict_prob, BANNED_WORDS
from pydantic import BaseModel, Field, EmailStr, HttpUrl, ValidationError, validator
from app.models.video import VideoUrls
import logging
from app.services.metrics_service import metrics_buffer
from app.services.expo import send_push_message

logger = logging.getLogger(__name__)

from app.services import recommendations

router = APIRouter()

# Fields only the profile owner (or an admin) may see.
PRIVATE_USER_FIELDS = ("email", "phone_number", "date_of_birth", "gender")
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.]{3,30}$")


def _parse_object_id(value: Any, detail: str = "Invalid user ID") -> ObjectId:
    """Turn user input into an ObjectId, or fail with 400 instead of a 500."""
    if isinstance(value, ObjectId):
        return value
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)
    return ObjectId(value)


def _is_admin_doc(user_doc: Optional[dict]) -> bool:
    if not user_doc:
        return False
    user_type = user_doc.get("user_type")
    user_type = getattr(user_type, "value", user_type)
    return isinstance(user_type, str) and user_type.lower() == UserType.ADMIN.value


async def _viewer_is_admin(db, viewer_id: Optional[str]) -> bool:
    if not viewer_id or not ObjectId.is_valid(viewer_id):
        return False
    viewer = await db.users.find_one({"_id": ObjectId(viewer_id)}, {"user_type": 1})
    return _is_admin_doc(viewer)


def _strip_private_fields(user_doc: dict) -> dict:
    """Null out contact/demographic fields so other users never see them."""
    for field in PRIVATE_USER_FIELDS:
        if field in user_doc:
            user_doc[field] = None
    return user_doc


async def get_optional_viewer(token: Optional[str] = Depends(oauth2_scheme_optional)) -> Optional[str]:
    """Return the logged-in user's id when a valid token is sent, else None."""
    if not token:
        return None
    try:
        return await get_current_user(token)
    except HTTPException:
        return None


def _check_profile_names(username: Optional[str] = None, display_name: Optional[str] = None) -> None:
    """Same username/display-name rules as registration (auth.register)."""
    if username is not None:
        if not USERNAME_RE.match(username):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username must be 3-30 characters and contain only letters, numbers, underscores and periods"
            )
        if predict_prob([username])[0] > 0.7 or any(w in username.lower() for w in BANNED_WORDS):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username contains inappropriate language"
            )
    if display_name is not None:
        if predict_prob([display_name])[0] > 0.7 or any(w in display_name.lower() for w in BANNED_WORDS):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Display name contains inappropriate language"
            )


@router.get("/search")
async def search_users_endpoint(
    q: str = Query(..., min_length=1, description="Username or full name (regex, case-insensitive, prefix)"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=50),
    current_user: str = Depends(get_current_active_user),
):
    """Regex search users by `username` or `display_name`.
    Uses prefix-anchored regex for index-friendly lookups and returns only needed fields.
    """
    db = get_database()

    term = q.strip()
    if not term:
        raise HTTPException(status_code=400, detail="Empty query")

    # Case-insensitive prefix as a range on collation indexes (users_username_ci,
    # users_display_name_ci): reads only the matches, unlike a /^term/i regex,
    # which has to check every user. U+FFFF sorts after everything in ICU.
    prefix = {"$gte": term, "$lt": term + "\uffff"}

    # Fetch current user's following list once and build a set for O(1) membership checks
    me = await db.users.find_one({"_id": ObjectId(current_user)}, {"following": 1})
    current_following = set(me.get("following", [])) if me else set()

    pipeline = [
        {"$match": {
            "is_active": True,
            "$or": [
                {"username": prefix},
                {"display_name": prefix},
            ],
        }},
        # Short prefixes ("a") can match most users: take the first matches off the
        # index, then sort, instead of fetching and sorting everyone.
        {"$limit": 500},
        {"$sort": { "created_at": -1, "_id": 1}},
        {"$skip": skip},
        {"$limit": limit},
        {"$project": {
            "_id": {"$toString": "$_id"},
            "username": 1,
            "display_name": 1,
            "profile_picture": 1,
            "followers_count": 1,
            "created_at": {"$dateToString": {"format": "%Y-%m-%dT%H:%M:%S.%LZ", "date": "$created_at"}},
        }}
    ]
    docs = await db.users.aggregate(pipeline, collation={"locale": "en", "strength": 2}).to_list(length=limit)
    for user in docs:
        try:
            user_oid = ObjectId(user["_id"])  # _id is a string due to $toString
        except Exception:
            user_oid = None
        user["is_following"] = (user_oid in current_following) if user_oid else False
    return json.loads(dumps(docs))

class RelationshipType(str, Enum):
    followers = "followers"
    following = "following"

class PushTokenRequest(BaseModel):
    expo_push_token: str = Field(..., min_length=1)

class UserCreate(BaseModel):
    username: str
    email: EmailStr
    password: str
    display_name: str
    user_type: UserType = UserType.STANDARD
    localization: dict
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: Optional[List[str]] = Field(default_factory=list)


 #Video detail model for responses
class VideoDetail(BaseModel):
    """Video detail with id and description"""
    id: str
    description: Optional[str] = None
    title: Optional[str] = None
    thumbnail_url: Optional[str] = None
    created_at: Optional[datetime] = None
    url: Optional[VideoUrls] = None
    views_count: Optional[int] = None
    # What the app needs to start playing a tapped grid tile before the
    # scoped feed's own request returns.
    remoteUrl_CF: Optional[str] = None
    media_type: Optional[str] = None
    images: List[str] = Field(default_factory=list)
    supports_landscape: bool = False
    trial: bool = False

class CompleteUserResponse(BaseModel):
    """Complete user response model with ALL fields"""
    # Basic fields
    id: str = Field(alias="_id")
    username: str
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = None
    display_name: str
    bio: Optional[str] = None
    profile_picture: Optional[HttpUrl] = None
    cover_picture: Optional[HttpUrl] = None
    
    # New demographic fields
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: List[str] = Field(default_factory=list)
    
    # User type and status
    user_type: str
    is_active: bool = True
    is_verified: bool = False
    verification_token: Optional[str] = None
    verification_token_expires: Optional[datetime] = None
    verified_at: Optional[datetime] = None
    
    # Localization and customization
    localization: Dict[str, Any]
    theme: Optional[Dict[str, Any]] = None
    features: Dict[str, Any] = Field(default_factory=dict)
    
    # Video preferences
    video_upload_limit: int = 90
    can_upload_music: bool = False
    can_create_ads: bool = False
    
    # Statistics
    followers_count: int = 0
    following_count: int = 0
    videos_count: int = 0
    likes_count: int = 0
    
    # Arrays of IDs (complete lists)
    bookmarked_videos: List[VideoDetail] = Field(default_factory=list)
    liked_videos: List[VideoDetail] = Field(default_factory=list)
    following: List[str] = Field(default_factory=list)
    followers: List[str] = Field(default_factory=list)
    
    # Timestamps
    created_at: datetime
    updated_at: datetime
    class Config:
        populate_by_name = True
        json_encoders = {
            ObjectId: str,
            datetime: lambda v: v.isoformat() if v else None
        }



class UserWithDetailsResponse(BaseModel):
    """User response with additional computed fields"""
    user: CompleteUserResponse
    # Additional computed fields
    is_following: bool = False  # If current user follows this user
    is_followed_by: bool = False  # If this user follows current user
    mutual_followers_count: int = 0  # Number of mutual followers
    recent_videos: List[VideoDetail] = Field(default_factory=list)  # Last 5 videos with details
    views: int = 0  # Number of mutual followers
    can_unblock: Optional[bool] = None  # If current user has blocked this user
    tier: Optional[str] = None  # Creator milestone tier (app/services/milestones.py)
    home_ground: Optional[Dict[str, Any]] = None  # Representing (app/services/home_ground.py)
    business: Optional[Dict[str, Any]] = None  # {"name", "category"}: a Wano-approved business ("business" switch)
    elsewhere: Optional[List[Dict[str, Any]]] = None  # verified accounts on other apps (bring_in.py), never added to Wano counts
    founding: Optional[Dict[str, Any]] = None  # {"country", "number"}: a Founding Creator ("founding" switch)
    blocked: Optional[bool] = None  # If this user has blocked current user
    
    
    class Config:
        json_encoders = {
            ObjectId: str,
            datetime: lambda v: v.isoformat() if v else None
        }

class UserUpdate(BaseModel):
    username: Optional[str] = None
    display_name: Optional[str] = None
    bio: Optional[str] = None
    profile_picture: Optional[str] = None
    cover_picture: Optional[str] = None
    localization: Optional[dict] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: Optional[List[str]] = None

class UserResponse(BaseModel):
    id: str = Field(alias="_id")
    username: str
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = None
    display_name: str
    user_type: UserType
    is_verified: bool = False
    created_at: datetime
    is_active: bool = True
    followers_count: int = 0
    following_count: int = 0
    videos_count: int = 0
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: List[str] = Field(default_factory=list)
    profile_picture: Optional[str] = None
    cover_picture: Optional[str] = None
    
    class Config:
        populate_by_name = True

class TagsUpdate(BaseModel):
    tags: List[str] = Field(..., description="List of user interest tags")

class FollowerResponse(BaseModel):
    """Response model for follower/following details with relationship flag"""
    id: str = Field(alias="_id")
    name: str = Field(alias="display_name")
    username: str
    picture: Optional[str] = Field(alias="profile_picture")
    is_following: bool = False  # whether current user follows this user
    
    class Config:
        populate_by_name = True
    
# Patch request model with all optional fields
class UserPatchRequest(BaseModel):
    """Patch request for updating user details - all fields optional"""
    display_name: Optional[str] = Field(None, min_length=1, max_length=100)
    bio: Optional[str] = Field(None, max_length=500)
    profile_picture: Optional[HttpUrl] = None
    cover_picture: Optional[HttpUrl] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: Optional[List[str]] = None
    
    # Localization updates
    localization: Optional[Dict[str, Any]] = None
    
    # Theme customization
    theme: Optional[Dict[str, Any]] = None
    
    # Feature flags (admin only or specific features)
    features: Optional[Dict[str, Any]] = None
    
    @validator('gender')
    def validate_gender(cls, v):
        if v is not None:
            valid_genders = ['male', 'female', 'other', 'prefer_not_to_say']
            if v.lower() not in valid_genders:
                raise ValueError(f'Gender must be one of: {", ".join(valid_genders)}')
            return v.lower()
        return v
    
    @validator('tags')
    def validate_tags(cls, v):
        if v is not None:
            # Normalize tags: lowercase, strip whitespace, remove duplicates
            normalized_tags = []
            for tag in v:
                normalized_tag = tag.strip().lower()
                if normalized_tag and normalized_tag not in normalized_tags:
                    normalized_tags.append(normalized_tag)
            return normalized_tags
        return v
    
    @validator('display_name')
    def validate_display_name(cls, v):
        if v is not None:
            # Remove extra whitespace
            return ' '.join(v.split())
        return v
    
    class Config:
        # Allow only the fields defined in the model
        extra = 'forbid'

# Enhanced response model with all user fields
class UserPatchResponse(BaseModel):
    """Response model for PATCH user endpoint"""
    id: str = Field(alias="_id")
    username: str
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = None
    display_name: str
    bio: Optional[str] = None
    profile_picture: Optional[str] = None
    cover_picture: Optional[str] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    tags: List[str] = Field(default_factory=list)
    localization: Dict[str, Any]
    theme: Optional[Dict[str, Any]] = None
    features: Dict[str, Any] = Field(default_factory=dict)
    is_verified: bool
    verified_at: Optional[datetime] = None
    followers_count: int = 0
    following_count: int = 0
    videos_count: int = 0
    likes_count: int = 0
    created_at: datetime
    updated_at: datetime
    
    class Config:
        populate_by_name = True

# Helper function to get user relationships (followers/following) and compute is_following for current user
async def get_user_relationships(
    db,
    user_ids: List[ObjectId],
    current_user_id: ObjectId
) -> List[FollowerResponse]:
    """Get user details for a list of user IDs (followers/following lists)
    and indicate whether the current user follows each one.
    """
    if not user_ids:
        return []

    # Fetch current user's following list once
    current_user = await db.users.find_one(
        {"_id": current_user_id},
        {"following": 1}
    )
    current_following = set(current_user.get("following", [])) if current_user else set()

    users_cursor = db.users.find(
        {"_id": {"$in": user_ids}, "is_active": True},
        {"_id": 1, "display_name": 1, "username": 1, "profile_picture": 1}
    )

    by_id = {}
    async for user in users_cursor:
        by_id[user["_id"]] = FollowerResponse(
            _id=str(user["_id"]),
            display_name=user.get("display_name", ""),
            username=user["username"],
            profile_picture=user.get("profile_picture"),
            is_following=user["_id"] in current_following
        )

    # Keep the caller's order. `$in` returns documents in index order, which
    # would throw away the order the page was chosen in: who was followed
    # first, or by name when searching.
    return [by_id[uid] for uid in user_ids if uid in by_id]

# Helper function to get video details
async def get_video_details(db, video_ids: List[ObjectId], viewer_id: Optional[str] = None) -> List[VideoDetail]:
    """Get video details for a list of video IDs"""
    if not video_ids:
        return []
    
    viewer_oid = ObjectId(viewer_id) if viewer_id and ObjectId.is_valid(viewer_id) else None
    viewer = await db.users.find_one({"_id": viewer_oid}, {"blocked_users": 1, "blocked_by": 1}) if viewer_oid else None
    blocked = set((viewer or {}).get("blocked_users", [])) | set((viewer or {}).get("blocked_by", []))
    # Lists show public posts; creators retain access to their own private items.
    cursor = db.videos.find({
        "_id": {"$in": video_ids},
        "is_active": True,
        "$and": [
                        {
            "$or": [
                {"isReadyToStream": True},
                {"isReadyToStream": {"$exists": False}}
                ]
            }
            ]
    })
    
    # Create a mapping to preserve order
    video_map = {}
    videos = [video async for video in cursor]
    creator_ids = list({video.get("creator_id") for video in videos if video.get("creator_id")})
    authors = {author["_id"]: author async for author in db.users.find(
        {"_id": {"$in": creator_ids}}, {"is_active": 1, "blocked_users": 1, "blocked_by": 1}
    )} if creator_ids else {}
    for video in videos:
        creator = video.get("creator_id")
        own = bool(viewer_oid) and str(creator) == str(viewer_oid)
        if not own:
            if creator in blocked or video.get("privacy", "public") != "public" or video.get("trial") is True:
                continue
            if video.get("status") in ("scheduled", "publishing", "cancelled") or (video.get("moderation") or {}).get("state") in ("held", "removed"):
                continue
            author = authors.get(creator)
            if not author or author.get("is_active") is False or viewer_oid in (author.get("blocked_users", []) + author.get("blocked_by", [])):
                continue
        urls = video.get("urls") if isinstance(video.get("urls"), dict) else None
        detail = dict(
            id=str(video["_id"]),
            description=video.get("description"),
            title=video.get("title"),
            thumbnail_url=urls.get("thumbnail") if urls else None,
            created_at=video.get("created_at"),
            views_count=video.get("views_count")
        )
        try:
            video_map[video["_id"]] = VideoDetail(**detail, url=urls)
        except ValidationError:
            # An older post with a malformed URL must not fail the whole profile.
            video_map[video["_id"]] = VideoDetail(**detail, url=None)
    
    # Return in the same order as video_ids
    return [video_map.get(vid) for vid in video_ids if vid in video_map]


@router.patch("/me", response_model=UserPatchResponse)
async def patch_user_profile(
    updates: UserPatchRequest = Body(..., example={
        "display_name": "John Doe",
        "bio": "Content creator and tech enthusiast",
        "gender": "male",
        "tags": ["technology", "gaming", "music"]
    }),
    current_user: str = Depends(get_current_active_user)
):
    """
    Partially update current user's profile
    
    - Only provided fields will be updated
    - Omitted fields remain unchanged
    - Returns the complete updated user profile
    """
    db = get_database()
    
    # Get current user
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Build update document from provided fields only
    update_doc = {}
    display_name_changed = False
    
    # Use dict to only process fields that were actually provided
    updates_dict = updates.dict(exclude_unset=True)
    
    # Process each field if provided
    if "display_name" in updates_dict:
        if updates.display_name is not None and user.get("display_name") != updates.display_name:
            _check_profile_names(display_name=updates.display_name)
            from app.services import reserved_names
            await reserved_names.check(get_database(), display_name=updates.display_name, user_id=current_user)
        update_doc["display_name"] = updates.display_name
        if user.get("display_name") != updates.display_name:
            display_name_changed = True
    
    if "bio" in updates_dict:
        update_doc["bio"] = updates.bio
    
    if "profile_picture" in updates_dict:
        update_doc["profile_picture"] = str(updates.profile_picture) if updates.profile_picture else None
    
    if "cover_picture" in updates_dict:
        update_doc["cover_picture"] = str(updates.cover_picture) if updates.cover_picture else None
    
    if "gender" in updates_dict:
        update_doc["gender"] = updates.gender
    
    if "date_of_birth" in updates_dict:
        from app.services import birthday_gate
        dob = await birthday_gate.profile_birthday(db, user, updates.date_of_birth)
        if dob is not None or not await birthday_gate.on(db):
            update_doc["date_of_birth"] = dob
    
    if "tags" in updates_dict:
        update_doc["tags"] = updates.tags
    
    # Handle nested objects
    if "localization" in updates_dict:
        # Merge with existing localization settings
        current_localization = user.get("localization") or {}
        updated_localization = {**current_localization, **(updates.localization or {})}
        update_doc["localization"] = updated_localization
    
    if "theme" in updates_dict:
        update_doc["theme"] = updates.theme
    
    # "features" holds server-controlled flags; users may not change them, so
    # anything sent in the patch is ignored.
    
    # Check if any updates were provided
    if not update_doc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid fields provided for update"
        )
    
    # Add metadata
    update_doc["updated_at"] = datetime.utcnow()
    
    # Perform the update
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$set": update_doc}
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Update failed"
        )
    
    # If display name changed, update all user's comments in the background
    if display_name_changed:
        asyncio.create_task(
            update_user_comments_display_name(
                db,
                current_user,
                updates.display_name
            )
        )
        logger.info(f"Initiated display name update for user {current_user}'s comments")
    
    # Get and return updated user
    updated_user = await db.users.find_one({"_id": ObjectId(current_user)})
    updated_user["_id"] = str(updated_user["_id"])
    
    return UserPatchResponse(**updated_user)

@router.post("/me/push-token")
async def add_push_token(
    payload: PushTokenRequest,
    current_user: str = Depends(get_current_active_user),
):
    """Add a device Expo push token to the current user (deduped)."""
    db = get_database()
    token = payload.expo_push_token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="Invalid push token")

    await db.users.update_many(
        {"_id": {"$ne": ObjectId(current_user)}, "expo_push_tokens": token},
        {"$pull": {"expo_push_tokens": token}},
    )
    await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$addToSet": {"expo_push_tokens": token}, "$set": {"updated_at": datetime.utcnow()}},
    )

    return {"message": "Push token added"}

@router.delete("/me/push-token")
async def remove_push_token(
    payload: PushTokenRequest,
    current_user: str = Depends(get_current_active_user),
):
    """Remove a device Expo push token from the current user."""
    db = get_database()
    token = payload.expo_push_token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="Invalid push token")

    await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$pull": {"expo_push_tokens": token}, "$set": {"updated_at": datetime.utcnow()}},
    )

    return {"message": "Push token removed"}

@router.delete("/delete", status_code=status.HTTP_204_NO_CONTENT)
async def permanently_delete_user(
    current_user: str = Depends(get_current_active_user),
):
    """
    Permanently delete a user:
    - Sets is_active to False
    - Sets username to 'deleted_user-<user_id>' (unique)
    - Sets display_name to 'Deleted User'
    - Removes cover_picture, profile_picture, and bio
    - Soft deletes all their videos
    - Removes phone number, reset OTP and password so the account can't be
      recovered or logged into
    """
    try:
        db = get_database()
        now = datetime.utcnow()

        # Check if user exists
        user = await db.users.find_one({"_id": ObjectId(current_user)})
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

        # Update user fields to mark as deleted and anonymize
        await db.users.update_one(
            {"_id": ObjectId(current_user)},
            {
                "$set": {
                    "is_active": False,
                    "username": f"deleted_user-{current_user}",
                    "display_name": "Deleted User",
                    "profile_picture": None,
                    "cover_picture": None,
                    "bio": None,
                    "password_hash": "",
                    "updated_at": now
                },
                # users.email has a partial unique index (string emails only),
                # so many deleted accounts without an email don't clash.
                "$unset": {
                    "phone_number": "",
                    "email": "",
                    "password_reset_otp_hash": "",
                    "password_reset_otp_expires": "",
                },
            }
        )

        # Soft delete all videos for this user
        await db.videos.update_many(
            {"creator_id": ObjectId(current_user)},
            {"$set": {"is_active": False, "updated_at": now}}
        )

        # Groups: their messages lose their words, they leave every group, owned groups pass on
        try:
            from app.services import groups_plus
            await groups_plus.forget_user(db, ObjectId(current_user))
        except Exception:
            logger.exception("groups cleanup failed for deleted account %s", current_user)

        return
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error permanently deleting user {current_user}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error permanently deleting user"
        )

@router.delete("/ban/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def ban_user(
    user_id: str,
    current_user: str = Depends(get_current_active_user),
):
    """
    Admin-only ban:
    - Anonymizes and deactivates the target user
    - Deletes their profile and cover pictures from Spaces
    - Deletes all their videos the same way DELETE /videos/{id} does: hidden,
      removed from Cloudflare Stream and Recombee, and their photos,
      thumbnails and pre-Stream originals removed from Spaces
    """
    db = get_database()
    now = datetime.utcnow()

    # Ensure the requester is an admin (checked here, not only via a
    # dependency, so direct calls are protected too).
    if not await _viewer_is_admin(db, current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required to ban users"
        )

    if not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID"
        )

    # Check if target user exists
    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # safe_ban: Ban on the team phone suspends (freeze and hide, nothing
    # deleted, undoable); the wipe is a separate owner step on the Admin page.
    from app.services import safe_mod, staff as staff_svc
    if await safe_mod.on(db):
        me = await db.users.find_one({"_id": ObjectId(current_user)})
        role = await staff_svc.effective_role(db, me) or "admin"
        if (user.get("mod_state") or {}).get("state") == "frozen":
            return
        await safe_mod.freeze(db, staff_svc.Staff(me, role, "app-ban"), user_id, "other",
                              note="Ban from the app (suspended, not wiped)")
        return

    # Read before the anonymize update below clears them.
    profile_picture_url = user.get("profile_picture")
    cover_picture_url = user.get("cover_picture")

    # Anonymize and deactivate the user
    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {
            "$set": {
                "is_active": False,
                "username": f"deleted_user-{user_id}",
                "email": f"deleted_user-{user_id}@wanoafrica.com",
                "display_name": "Deleted User",
                "profile_picture": None,
                "cover_picture": None,
                "bio": None,
                "updated_at": now
            }
        }
    )

    # Profile and cover pictures, each skipped if another account or video
    # uses the same file.
    for picture_url in (profile_picture_url, cover_picture_url):
        await delete_spaces_file_if_unused(
            db, picture_url, exclude_user_id=ObjectId(user_id)
        )

    # Delete every active video exactly as DELETE /videos/{id} would. Videos
    # the user already deleted were cleaned up at the time and are skipped.
    # Scheduled posts are hidden but not deleted, so they're included, or they
    # would still go live after the ban.
    # Collected first so the deletes don't change what the cursor is reading.
    videos = [
        video
        async for video in db.videos.find({
            "creator_id": ObjectId(user_id),
            "$or": [
                {"is_active": {"$ne": False}},
                {"status": {"$in": [SCHEDULED, PUBLISHING]}},
            ],
        })
    ]
    for video in videos:
        await soft_delete_video(db, video)

    # Groups and chat photos (2.3.78): their group messages lose words, photos and videos; they leave every group
    try:
        from app.services import groups_plus
        await groups_plus.forget_user(db, ObjectId(user_id))
    except Exception:
        logger.exception("groups cleanup failed for banned account %s", user_id)

    return

@router.post('/block_user/{target_user}', status_code=status.HTTP_204_NO_CONTENT)
async def block_user(
    target_user: str,
    current_user: str = Depends(get_current_active_user)):
    """
    Block a user:
    - Adds target_user to current_user's blocked_users list
    - Adds current_user to target_user's blocked_by list
    """
    db = get_database()

    current_user_id = _parse_object_id(current_user)
    target_user_id = _parse_object_id(target_user)
    if current_user_id == target_user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot block yourself"
        )

    if not await db.users.find_one({"_id": target_user_id}, {"_id": 1}):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    try:
        # 1. Add target_user to blocked_users of current_user
        await db.users.update_one(
            {"_id": current_user_id},
            {"$addToSet": {"blocked_users": target_user_id}}
        )

        # 2. Add current_user to blocked_by of target_user
        await db.users.update_one(
            {"_id": target_user_id},
            {"$addToSet": {"blocked_by": current_user_id}}
        )
    except Exception as e:
        logger.error(f"Error blocking user {target_user} by {current_user}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error blocking user"
        )

@router.post('/unblock_user/{target_user}', status_code=status.HTTP_204_NO_CONTENT)
async def unblock_user(
    target_user: str,
    current_user: str = Depends(get_current_active_user)):
    """
    Unblock a user:
    - Removes target_user from current_user's blocked_users list
    - Removes current_user from target_user's blocked_by list
    """
    db = get_database()

    current_user_id = _parse_object_id(current_user)
    target_user_id = _parse_object_id(target_user)
    if current_user_id == target_user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot unblock yourself"
        )

    if not await db.users.find_one({"_id": target_user_id}, {"_id": 1}):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    try:
        # 1. Remove target_user from blocked_users of current_user
        await db.users.update_one(
            {"_id": current_user_id},
            {"$pull": {"blocked_users": target_user_id}}
        )

        # 2. Remove current_user from blocked_by of target_user
        await db.users.update_one(
            {"_id": target_user_id},
            {"$pull": {"blocked_by": current_user_id}}
        )
    except Exception as e:
        logger.error(f"Error unblocking user {target_user} by {current_user}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error unblocking user"
        )

# All /me... routes are declared before the /{user_id}... routes so that
# e.g. PUT /users/me is not captured by PUT /users/{user_id} (user_id="me").
@router.get("/me/liked-videos", response_model=List[VideoDetail])
async def get_my_liked_videos(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: str = Depends(get_current_active_user)
):
    """Get current user's liked videos with details"""
    db = get_database()
    
    # Get user
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Get liked video IDs with pagination
    liked_video_ids = (user.get("liked_videos") or [])[skip:skip + limit]
    
    # Get video details
    video_details = await get_video_details(db, liked_video_ids, current_user)
    
    return video_details

@router.get("/me/bookmarked-videos", response_model=List[VideoDetail])
async def get_my_bookmarked_videos(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: str = Depends(get_current_active_user)
):
    """Get current user's bookmarked videos with details"""
    db = get_database()
    
    # Get user
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Get bookmarked video IDs with pagination
    bookmarked_video_ids = (user.get("bookmarked_videos") or [])[skip:skip + limit]
    
    # Get video details
    video_details = await get_video_details(db, bookmarked_video_ids, current_user)
    
    return video_details

@router.patch("/me/localization", response_model=UserPatchResponse)
async def patch_user_localization(
    country: Optional[str] = None,
    languages: Optional[List[str]] = None,
    tribes: Optional[List[str]] = None,
    current_user: str = Depends(get_current_active_user)
):
    """Update user's localization preferences"""
    db = get_database()
    
    # Build update for specific localization fields
    localization_update = {}
    if country is not None:
        localization_update["localization.country"] = country
    if languages is not None:
        localization_update["localization.languages"] = languages
    if tribes is not None:
        localization_update["localization.tribes"] = tribes
    
    if not localization_update:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No localization fields provided"
        )
    
    localization_update["updated_at"] = datetime.utcnow()
    
    # Update user
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$set": localization_update}
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found or update failed"
        )
    
    # Get and return updated user
    updated_user = await db.users.find_one({"_id": ObjectId(current_user)})
    updated_user["_id"] = str(updated_user["_id"])
    
    return UserPatchResponse(**updated_user)

@router.patch("/me/theme", response_model=UserPatchResponse)
async def patch_user_theme(
    primary_color: Optional[str] = None,
    accent_color: Optional[str] = None,
    font_family: Optional[str] = None,
    dark_mode: Optional[bool] = None,
    current_user: str = Depends(get_current_active_user)
):
    """Update user's theme customization"""
    db = get_database()
    
    # Get current theme
    user = await db.users.find_one(
        {"_id": ObjectId(current_user)},
        {"theme": 1}
    )
    
    current_theme = dict((user or {}).get("theme") or {})
    
    # Merge updates with current theme
    if primary_color is not None:
        current_theme["primary_color"] = primary_color
    if accent_color is not None:
        current_theme["accent_color"] = accent_color
    if font_family is not None:
        current_theme["font_family"] = font_family
    if dark_mode is not None:
        current_theme["dark_mode"] = dark_mode
    
    # Update user
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {
            "$set": {
                "theme": current_theme,
                "updated_at": datetime.utcnow()
            }
        }
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found or update failed"
        )
    
    # Get and return updated user
    updated_user = await db.users.find_one({"_id": ObjectId(current_user)})
    updated_user["_id"] = str(updated_user["_id"])
    
    return UserPatchResponse(**updated_user)

@router.get("/me/profile", response_model=UserResponse)
async def get_my_profile(current_user: str = Depends(get_current_active_user)):
    """Get current user's profile"""
    db = get_database()
    
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    user["_id"] = str(user["_id"])
    return UserResponse(**user)

class CityIn(BaseModel):
    city: Optional[str] = None


_CITY = re.compile(r"^[^\W\d_][\w .'\-]{1,59}$", re.UNICODE)


@router.put("/me/city")
async def set_my_city(body: CityIn, current_user: str = Depends(get_current_active_user)):
    """The viewer's city, for the local mix in For You. null clears it."""
    db = get_database()
    if body.city is None:
        await db.users.update_one({"_id": ObjectId(current_user)},
                                  {"$unset": {"localization.city": "", "localization.city_key": ""}})
        return {"city": None}
    name = " ".join(body.city.split())
    if not _CITY.match(name) or any(ch.isdigit() for ch in name) or "$" in name:
        raise HTTPException(status_code=422, detail="Enter a city name (letters only, up to 60)")
    name = " ".join(w[:1].upper() + w[1:].lower() for w in name.split(" "))
    await db.users.update_one({"_id": ObjectId(current_user)},
                              {"$set": {"localization.city": name, "localization.city_key": name.casefold()}})
    return {"city": name}


@router.put("/me/tags", response_model=UserResponse)
async def update_user_tags(
    tags_update: TagsUpdate,
    current_user: str = Depends(get_current_active_user)
):
    """Update user's interest tags (replaces all existing tags)"""
    db = get_database()
    
    # Normalize tags
    normalized_tags = []
    for tag in tags_update.tags:
        normalized_tag = tag.strip().lower()
        if normalized_tag and normalized_tag not in normalized_tags:
            normalized_tags.append(normalized_tag)
    
    # Update user tags
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {
            "$set": {
                "tags": normalized_tags,
                "updated_at": datetime.utcnow()
            }
        }
    )
    
    if result.matched_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    user["_id"] = str(user["_id"])
    await recommendations.set_user_profile(user)
    return UserResponse(**user)

@router.post("/me/tags/add", response_model=UserResponse)
async def add_user_tags(
    tags_update: TagsUpdate,
    current_user: str = Depends(get_current_active_user)
):
    """Add tags to user's interests without replacing existing ones"""
    db = get_database()
    
    # Normalize new tags
    new_tags = [tag.strip().lower() for tag in tags_update.tags if tag.strip()]
    
    # Add tags using $addToSet to avoid duplicates
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {
            "$addToSet": {"tags": {"$each": new_tags}},
            "$set": {"updated_at": datetime.utcnow()}
        }
    )
    
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    user["_id"] = str(user["_id"])
    await recommendations.set_user_profile(user)
    return UserResponse(**user)

@router.delete("/me/tags", response_model=UserResponse)
async def remove_user_tags(
    tags_update: TagsUpdate,
    current_user: str = Depends(get_current_active_user)
):
    """Remove specific tags from user's interests"""
    db = get_database()
    
    # Normalize tags to remove
    tags_to_remove = [tag.strip().lower() for tag in tags_update.tags if tag.strip()]
    
    # Remove tags using $pull
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {
            "$pull": {"tags": {"$in": tags_to_remove}},
            "$set": {"updated_at": datetime.utcnow()}
        }
    )
    
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    user["_id"] = str(user["_id"])
    await recommendations.set_user_profile(user)
    return UserResponse(**user)

@router.put("/me", response_model=UserResponse)
async def update_me(
    user_update: UserUpdate,
    current_user: str = Depends(get_current_active_user)
):
    """Update current user's profile"""
    db = get_database()
    
    # Get current user data
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Build update document
    update_doc = {}
    display_name_changed = False
    
    if user_update.display_name is not None:
        update_doc["display_name"] = user_update.display_name
        # Check if display name is changing
        if user.get("display_name") != user_update.display_name:
            _check_profile_names(display_name=user_update.display_name)
            from app.services import reserved_names
            await reserved_names.check(get_database(), display_name=user_update.display_name, user_id=current_user)
            display_name_changed = True
            
    if user_update.bio is not None:
        update_doc["bio"] = user_update.bio
    if user_update.profile_picture is not None:
        update_doc["profile_picture"] = user_update.profile_picture
    if user_update.gender is not None:
        update_doc["gender"] = user_update.gender
    if user_update.date_of_birth is not None:
        from app.services import birthday_gate
        dob = await birthday_gate.profile_birthday(db, user, user_update.date_of_birth)
        if dob is not None:
            update_doc["date_of_birth"] = dob
    if user_update.tags is not None:
        update_doc["tags"] = user_update.tags
    
    if not update_doc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update"
        )
    
    update_doc["updated_at"] = datetime.utcnow()
    
    # Update user
    result = await db.users.update_one(
        {"_id": ObjectId(current_user)},
        {"$set": update_doc}
    )
    
    if result.modified_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User update failed"
        )
    
    # If display name changed, update all user's comments
    if display_name_changed:
        # Run this in the background to not block the response
        asyncio.create_task(
            update_user_comments_display_name(
                db, 
                current_user, 
                user_update.display_name
            )
        )
    
    # Get updated user
    user = await db.users.find_one({"_id": ObjectId(current_user)})
    user["_id"] = str(user["_id"])
    return UserResponse(**user)

@router.get("/{user_id}/complete", response_model=UserWithDetailsResponse)
async def get_user_complete(
    user_id: str,
    include_videos: bool = Query(False, description="Include user's recent videos"),
    include_liked: bool = Query(False, description="Include user's liked videos details"),
    video_skip: int = Query(0, ge=0, description="Skip N recent videos when include_videos is true"),
    video_limit: int = Query(200, ge=1, le=200, description="Limit recent videos when include_videos is true"),
    current_user: str = Depends(get_current_active_user)
):
    """
    Get complete user data with ALL fields
    
    - Returns all user fields including video details (not just IDs)
    - Includes relationship status with current user
    - Optionally includes recent videos
    - Sensitive fields like password_hash are excluded
    """
    db = get_database()
    
    # Validate user_id
    if not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID format"
        )
    
    # Get the requested user
    user = await db.users.find_one({"_id": ObjectId(user_id)})
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Get video details for bookmarked and liked videos
    if current_user == user_id:
        bookmarked_video_details = await get_video_details(
            db, 
            user.get("bookmarked_videos", []), current_user
        )
    else:
        bookmarked_video_details = []

    if include_liked:
        liked_video_details = await get_video_details(
            db, 
            user.get("liked_videos", []), current_user
        )
    else:
        liked_video_details = []
    
    like_count = await metrics_buffer.get_user_videos_like_count(user_id)
    
    # Convert ObjectId fields to strings
    user_data = {
        **user,
        "_id": str(user["_id"]),
        "bookmarked_videos": bookmarked_video_details,
        "liked_videos": liked_video_details,
        "likes_count": like_count,
        "following": [str(uid) for uid in user.get("following", [])],
        "followers": [str(uid) for uid in user.get("followers", [])]
    }
    
    # Remove sensitive fields
    user_data.pop("password_hash", None)
    user_data.pop("verification_token", None)
    user_data.pop("verification_token_expires", None)

    # Contact and demographic fields are for the owner (and admins) only.
    is_owner = current_user == user_id
    if not is_owner and not await _viewer_is_admin(db, current_user):
        _strip_private_fields(user_data)
    
    # Create base response
    try:
        complete_user = CompleteUserResponse(**user_data)
    except Exception:
        # A single malformed document must not take the whole profile screen down
        # without telling us which one it was.
        logger.exception("Failed to build CompleteUserResponse for user %s", user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not load this profile. Please try again."
        )
    
    # Calculate relationship status
    current_user_oid = ObjectId(current_user)
    is_following = current_user_oid in user.get("followers", [])
    is_followed_by = current_user_oid in user.get("following", [])
    
    # Calculate mutual followers
    if current_user != user_id:
         # 🔒 Blocking check (current user’s perspective)
        current_user_oid = ObjectId(current_user)

        # Fetch current user’s blocking info
        current_user_data = await db.users.find_one(
            {"_id": current_user_oid},
            {"blocked_users": 1, "blocked_by": 1}
        )

        if not current_user_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Current user not found"
            )

        blocked_users = current_user_data.get("blocked_users", [])
        blocked_by = current_user_data.get("blocked_by", [])

        is_blocked_by_me = ObjectId(user_id) in blocked_users
        is_blocked_by_them = ObjectId(user_id) in blocked_by

        if is_blocked_by_me or is_blocked_by_them:
            # Return a sanitized "deleted account" representation when there's a blocking relationship
            deleted_user = {
                **user,
                "_id": str(user["_id"]),
                "username": f"deleted_user",
                "email": f"deleted_user@wanoafrica.com",
                "phone_number": None,
                "date_of_birth": None,
                "gender": None,
                "display_name": "Deleted Account",
                "bio": None,
                "profile_picture": None,
                "cover_picture": None,
                "is_active": False,
                "is_verified": False,
                "verification_token": None,
                "verification_token_expires": None,
                "verified_at": None,
                "localization": user.get("localization", {}),
                "theme": None,
                "features": {},
                "tags": [],
                "bookmarked_videos": [],
                "liked_videos": [],
                "following": [],
                "followers": [],
                "followers_count": 0,
                "following_count": 0,
                "videos_count": 0,
                "likes_count": 0,
                "created_at": user.get("created_at") or datetime.utcnow(),
                "updated_at": datetime.utcnow()
            }

            complete_blocked = CompleteUserResponse(**deleted_user)

            response = UserWithDetailsResponse(
                user=complete_blocked,
                is_following=False,
                is_followed_by=False,
                mutual_followers_count=0,
                recent_videos=[],
                views=0,
                can_unblock=is_blocked_by_me,
                blocked=is_blocked_by_them or is_blocked_by_me,
            )
            return response
        else:
            # Calculate mutual followers
            current_user_data = await db.users.find_one(
                {"_id": current_user_oid},
                {"followers": 1}
            )
            if current_user_data:
                # mutuals disabled for now
                # user_followers_set = set(user.get("followers", []))
                # current_followers_set = set(current_user_data.get("followers", []))
                # mutual_followers_count = len(user_followers_set.intersection(current_followers_set))
                mutual_followers_count = 0
            else:
                mutual_followers_count = 0
    else:
        mutual_followers_count = 0
    
    # Prepare response
    response_data = {
        "user": complete_user,
        "is_following": is_following,
        "is_followed_by": is_followed_by,
        "mutual_followers_count": mutual_followers_count,
        "recent_videos": []
    }
    
    # Include recent videos if requested
    if include_videos:
        # Trial posts (app/services/creator_push.py) show only to their creator.
        trial_filter = {} if str(user_id) == str(current_user) else {"trial": {"$ne": True}}
        videos_cursor = db.videos.find(
            {
            **trial_filter,
            "creator_id": ObjectId(user_id),
            "is_active": True,
            "privacy": "public",
            "$and": [
                {
                "$or": [
                    {"isReadyToStream": True},
                    {"isReadyToStream": {"$exists": False}}
                ]
                }
            ]
            }
        ).sort("created_at", -1).skip(video_skip).limit(video_limit)
        
        recent_videos = []
        async for video in videos_cursor:
            recent_videos.append(VideoDetail(
                id=str(video["_id"]),
                description=video.get("description"),
                title=video.get("title"),
                thumbnail_url=video.get("urls", {}).get("thumbnail") if video.get("urls") else None,
                created_at=video.get("created_at"),
                views_count=video.get("views_count"),
                remoteUrl_CF=video.get("remoteUrl_CF"),
                media_type=video.get("media_type"),
                images=video.get("images") or [],
                supports_landscape=bool(video.get("supports_landscape")),
                trial=video.get("trial") is True,
            ))
        
        response_data["recent_videos"] = recent_videos
    
    from app.services import home_ground as _hg
    response_data["home_ground"] = _hg.place_label(user) if user.get("home_ground") else None
    if user.get("tier") in ("rising", "star", "gold", "legend"):
        response_data["tier"] = user["tier"]
    if isinstance(user.get("business"), dict) and user["business"].get("state") == "approved":
        from app.services import business as _biz
        if await _biz.on(db):
            response_data["business"] = _biz.label(user)
    if user.get("handles") or user.get("founding"):
        from app.services import bring_in as _bi
        if user.get("handles") and await _bi.on(db, _bi.TIKTOK_SWITCH):
            response_data["elsewhere"] = _bi.public_elsewhere(user) or None
        if user.get("founding") and await _bi.on(db, _bi.FOUNDING_SWITCH):
            response_data["founding"] = _bi.founding_public(user)
    return UserWithDetailsResponse(**response_data)

@router.get("/{user_id}/raw", response_model=Dict[str, Any])
async def get_user_raw(
    user_id: str,
    current_user: str = Depends(get_current_active_user)
):
    """
    Get raw user data (admin endpoint or self only)
    
    - Returns absolutely ALL fields except password_hash
    - Includes internal fields
    - Restricted to user themselves or admins
    """
    db = get_database()
    target_oid = _parse_object_id(user_id)
    
    # Check permissions - only allow user to view their own complete data, or admins
    if current_user != user_id:
        if not await _viewer_is_admin(db, current_user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can only view your own complete data"
            )
    
    # Get user with all fields
    user = await db.users.find_one({"_id": target_oid})
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Convert all ObjectIds to strings
    def convert_objectids(obj):
        if isinstance(obj, ObjectId):
            return str(obj)
        elif isinstance(obj, list):
            return [convert_objectids(item) for item in obj]
        elif isinstance(obj, dict):
            return {key: convert_objectids(value) for key, value in obj.items()}
        elif isinstance(obj, datetime):
            return obj.isoformat()
        return obj
    
    user_dict = convert_objectids(dict(user))
    
    # Remove only the password hash for security
    user_dict.pop("password_hash", None)
    
    return user_dict

STATS_MAX_VIDEOS = 1000

@router.get("/{user_id}/stats/detailed")
async def get_user_detailed_stats(
    user_id: str,
    current_user: str = Depends(get_current_active_user)
):
    """
    Get detailed statistics about a user
    
    Includes:
    - Total video views
    - Total likes received
    - Engagement rate
    - Growth metrics
    - Content categories
    """
    db = get_database()
    target_oid = _parse_object_id(user_id)
    
    # Verify user exists
    user = await db.users.find_one({"_id": target_oid})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Aggregate video statistics
    pipeline = [
        {"$match": {
            "creator_id": target_oid, 
            "is_active": True,
            "$and": [
                        {
            "$or": [
                {"isReadyToStream": True},
                {"isReadyToStream": {"$exists": False}}
                ]
            }
            ]
            }},
        {
            "$group": {
                "_id": None,
                "total_videos": {"$sum": 1},
                "total_views": {"$sum": "$views_count"},
                "total_likes": {"$sum": "$likes_count"},
                "total_comments": {"$sum": "$comments_count"},
                "total_shares": {"$sum": "$shares_count"},
                "avg_duration": {"$avg": "$duration"},
                "categories": {"$addToSet": "$category"},
                "hashtags": {"$push": "$hashtags"}
            }
        }
    ]
    
    stats_result = await db.videos.aggregate(pipeline).to_list(1)
    video_stats = stats_result[0] if stats_result else {
        "total_videos": 0,
        "total_views": 0,
        "total_likes": 0,
        "total_comments": 0,
        "total_shares": 0,
        "avg_duration": 0,
        "categories": [],
        "hashtags": []
    }
    
    # Add buffered counts to the totals
    user_videos = await db.videos.find(
        {"creator_id": target_oid, "is_active": True}, 
        {"_id": 1}
    ).limit(STATS_MAX_VIDEOS).to_list(STATS_MAX_VIDEOS)
    
    total_buffered_views = 0
    total_buffered_likes = 0  
    total_buffered_comments = 0
    
    # Get only the buffered portion (not total), since DB counts are already
    # included. One lock for the whole pass instead of one per video.
    async with metrics_buffer._lock:
        for video in user_videos:
            video_id = str(video["_id"])
            total_buffered_views += metrics_buffer.views_buffer.get(video_id, 0)
            total_buffered_likes += metrics_buffer.likes_buffer.get(video_id, 0)
            total_buffered_comments += metrics_buffer.comments_buffer.get(video_id, 0)
    
    # Add buffered counts to database totals
    video_stats["total_views"] += total_buffered_views
    video_stats["total_likes"] += total_buffered_likes
    video_stats["total_comments"] += total_buffered_comments
    
    # Flatten and count hashtags
    all_hashtags = []
    for hashtag_list in video_stats.get("hashtags", []):
        if isinstance(hashtag_list, list):
            all_hashtags.extend(hashtag_list)
    
    hashtag_counts = {}
    for tag in all_hashtags:
        hashtag_counts[tag] = hashtag_counts.get(tag, 0) + 1
    
    is_owner = current_user == user_id
    can_see_private = is_owner or await _viewer_is_admin(db, current_user)

    # Sort hashtags by frequency
    top_hashtags = sorted(hashtag_counts.items(), key=lambda x: x[1], reverse=True)[:10]
    
    # Calculate engagement rate
    total_engagements = (
        video_stats["total_likes"] + 
        video_stats["total_comments"] + 
        video_stats["total_shares"]
    )
    engagement_rate = (
        (total_engagements / video_stats["total_views"] * 100) 
        if video_stats["total_views"] > 0 else 0
    )
    
    return {
        "user_id": user_id,
        "username": user["username"],
        "account_stats": {
            "followers_count": user.get("followers_count", 0),
            "following_count": user.get("following_count", 0),
            "videos_count": user.get("videos_count", 0),
            "liked_videos_count": len(user.get("liked_videos", [])),
            "bookmarked_videos_count": len(user.get("bookmarked_videos", []))
        },
        "content_stats": {
            "total_videos": video_stats["total_videos"],
            "total_views": video_stats["total_views"],
            "total_likes": video_stats["total_likes"],
            "total_comments": video_stats["total_comments"],
            "total_shares": video_stats["total_shares"],
            "average_video_duration": round(video_stats["avg_duration"], 2) if video_stats["avg_duration"] else 0,
            "engagement_rate": round(engagement_rate, 2),
            "categories": video_stats["categories"],
            "top_hashtags": [{"tag": tag, "count": count} for tag, count in top_hashtags]
        },
        "profile_info": {
            "is_verified": user.get("is_verified", False),
            "created_at": user["created_at"].isoformat() if user.get("created_at") else None,
            "tags": user.get("tags", []),
            "localization": (user.get("localization") or {}) if can_see_private else {}
        }
    }

# Helper function (should already exist from previous updates)
async def update_user_comments_display_name(db, user_id: str, new_display_name: str):
    """Update display name in all user's comments"""
    try:
        result = await db.comments.update_many(
            {"user_id": ObjectId(user_id)},
            {
                "$set": {
                    "user_display_name": new_display_name,
                    "updated_at": datetime.utcnow()
                }
            }
        )
        logger.info(f"Updated {result.modified_count} comments with new display name for user {user_id}")
    except Exception as e:
        logger.error(f"Failed to update comments display name: {e}")

@router.post("/", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    user: UserCreate,
    current_user: str = Depends(get_current_active_user),
):
    """Create a new user (admin only).

    This endpoint lets the caller choose `user_type`, including admin, so it
    must never be reachable without an admin login: an open version let anyone
    mint an admin account and then ban users or delete any video. Regular
    signups go through POST /auth/register, which always creates a standard
    account.
    """
    db = get_database()

    requesting_user = await db.users.find_one(
        {"_id": ObjectId(current_user)}, {"user_type": 1}
    )
    if not requesting_user or requesting_user.get("user_type") != UserType.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required to create users"
        )

    ensure_not_disposable_email(user.email)
    
    # Check if username or email already exists
    existing_user = await db.users.find_one({
        "$or": [
            {"username": user.username},
            {"email": user.email}
        ]
    })
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered"
        )
    
    # Generate verification token
    verification_data = create_verification_token(user.email)
    
    # Create user document
    user_doc = {
        **user.dict(exclude={"password"}),
        "password_hash": get_password_hash(user.password),
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
        "is_active": True,
        "is_verified": False,  # Not verified by default
        "verification_token": verification_data["token"],
        "verification_token_expires": verification_data["expires"],
        "verified_at": None,
        "followers_count": 0,
        "following_count": 0,
        "videos_count": 0,
        "likes_count": 0,
        "gender": user.gender,
        "date_of_birth": user.date_of_birth,
        "tags": user.tags if user.tags else []
    }
    
    # Add type-specific fields
    if user.user_type == UserType.STANDARD:
        user_doc.update({
            "bookmarked_videos": [],
            "liked_videos": [],
            "following": [],
            "followers": []
        })
    
    result = await db.users.insert_one(user_doc)
    user_doc["_id"] = str(result.inserted_id)
    
    return UserResponse(**user_doc)

@router.get("/", response_model=List[UserResponse])
async def get_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    user_type: Optional[UserType] = None,
    current_user: str = Depends(get_current_active_user),
):
    """Get all users with pagination (login required).

    Contact and demographic fields are only included for the viewer's own
    entry, or for every entry when the viewer is an admin.
    """
    db = get_database()
    viewer_is_admin = await _viewer_is_admin(db, current_user)
    
    query = {"is_active": True}
    if user_type:
        query["user_type"] = user_type
    
    cursor = db.users.find(query).skip(skip).limit(limit)
    users = []
    async for user in cursor:
        user["_id"] = str(user["_id"])
        if not viewer_is_admin and user["_id"] != current_user:
            _strip_private_fields(user)
        users.append(UserResponse(**user))
    
    return users

@router.get("/{user_id}", response_model=UserResponse)
@_guest_safe.adults_only_for_guests(viewer_arg="viewer", whole_404=True)
async def get_user(
    user_id: str,
    viewer: Optional[str] = Depends(get_optional_viewer),
):
    """Get a specific user by ID (public; private fields only for owner/admin)"""
    db = get_database()
    target_oid = _parse_object_id(user_id)
    
    user = await db.users.find_one({"_id": target_oid})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    user["_id"] = str(user["_id"])
    if viewer != user["_id"] and not await _viewer_is_admin(db, viewer):
        _strip_private_fields(user)
    return UserResponse(**user)

@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    user_update: UserUpdate,
    current_user: str = Depends(get_current_active_user)
):
    """Update a user (only the user themselves can update)"""
    db = get_database()
    target_oid = _parse_object_id(user_id)
    
    # Verify user is updating their own profile
    if user_id != current_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Can only update your own profile"
        )
    
    # Check for username uniqueness if username is being updated
    if user_update.username is not None:
        # Keep original case for username
        user_update.username = user_update.username.strip()
    
    current_user_doc = await db.users.find_one({"_id": target_oid})
    if not current_user_doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Same name rules as registration, applied only when the value changes.
    new_username = user_update.username
    if new_username is not None and new_username == current_user_doc.get("username"):
        new_username = None
    new_display_name = user_update.display_name
    if new_display_name is not None and new_display_name == current_user_doc.get("display_name"):
        new_display_name = None
    _check_profile_names(username=new_username, display_name=new_display_name)
    from app.services import reserved_names
    await reserved_names.check(get_database(), username=new_username, display_name=new_display_name, user_id=current_user)
    
    if new_username is not None:
        # Check if the new username is already taken
        existing_user = await db.users.find_one({
            "username": new_username,
            "_id": {"$ne": target_oid}  # Exclude current user
        })
        
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username is already taken"
            )
    
    update_data = {
        k: v for k, v in user_update.dict(exclude_unset=True).items()
    }
    update_data["updated_at"] = datetime.utcnow()
    
    result = await db.users.update_one(
        {"_id": target_oid},
        {"$set": update_data}
    )
    
    if result.matched_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    user = await db.users.find_one({"_id": target_oid})
    user["_id"] = str(user["_id"])
    return UserResponse(**user)

@router.post("/{user_id}/follow", status_code=status.HTTP_200_OK)
async def follow_user(
    user_id: str,
    current_user: str = Depends(get_current_active_user),
    background_tasks: BackgroundTasks = None,
):
    """Follow a user"""
    db = get_database()
    target_oid = _parse_object_id(user_id)
    me_oid = _parse_object_id(current_user)
    
    if target_oid == me_oid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot follow yourself"
        )
    
    # Check if target user exists
    target_user = await db.users.find_one({"_id": target_oid})
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Add to following list only if not already there. The filter makes the
    # check and the write one atomic step, so double taps / concurrent
    # requests can't count the same follow twice.
    result = await db.users.update_one(
        {"_id": me_oid, "following": {"$ne": target_oid}},
        {
            "$addToSet": {"following": target_oid},
            "$inc": {"following_count": 1}
        }
    )
    if result.modified_count != 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Already following this user"
        )
    
    # Add to followers list
    await db.users.update_one(
        {"_id": target_oid, "followers": {"$ne": me_oid}},
        {
            "$addToSet": {"followers": me_oid},
            "$inc": {"followers_count": 1}
        }
    )

    current_user_doc = await db.users.find_one(
        {"_id": me_oid}, {"display_name": 1, "username": 1, "profile_picture": 1}
    ) or {}

    await db.notifications.insert_one({
        "recipient_id": target_oid,
        "type": "follow",
        "user_id": me_oid,
        "post_id": None,
        "date": datetime.utcnow(),
    })

    if background_tasks is not None:
        display_name = current_user_doc.get("display_name") or current_user_doc.get("username") or "Someone"
        username = current_user_doc.get("username") or "unknown"
        profile_image = current_user_doc.get("profile_picture")
        recipient_tokens = target_user.get("expo_push_tokens") or []
        for token in recipient_tokens:
            background_tasks.add_task(
                send_push_message,
                token,
                "Tap to view their profile",
                {"follower_id": str(current_user)},
                f"{display_name}(@{username}) started following you",
                profile_image,
            )
    
    return {"message": "Successfully followed user"}

@router.delete("/{user_id}/follow", status_code=status.HTTP_200_OK)
async def unfollow_user(
    user_id: str,
    current_user: str = Depends(get_current_active_user)
):
    """Unfollow a user"""
    db = get_database()
    target_oid = _parse_object_id(user_id)
    me_oid = _parse_object_id(current_user)
    
    if target_oid == me_oid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot unfollow yourself"
        )
    
    if not await db.users.find_one({"_id": target_oid}, {"_id": 1}):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Remove from following list only if actually following (atomic check).
    result = await db.users.update_one(
        {"_id": me_oid, "following": target_oid},
        {
            "$pull": {"following": target_oid},
            "$inc": {"following_count": -1}
        }
    )
    if result.modified_count != 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Not following this user"
        )
    
    # Remove from followers list
    await db.users.update_one(
        {"_id": target_oid, "followers": me_oid},
        {
            "$pull": {"followers": me_oid},
            "$inc": {"followers_count": -1}
        }
    )

    await db.notifications.delete_one({
        "type": "follow",
        "recipient_id": target_oid,
        "user_id": me_oid,
    })

    return {"message": "Successfully unfollowed user"}

@router.get("/{user_id}/relationships", response_model=List[FollowerResponse])
async def get_user_relationships_endpoint(
    user_id: str,
    relationship_type: RelationshipType,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    q: Optional[str] = Query(None, max_length=64,
                             description="Filter by username or display name"),
    current_user: str = Depends(get_current_active_user),
):
    """Get a page of user relationships (followers or following); at most 100 per request.

    With `q`, only those whose username or display name contains it are
    returned. Without it the page keeps the order people were followed in.
    """
    db = get_database()

    # Validate user_id format
    if not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID format"
        )

    # Only the one array is read: a heavy account's other arrays (following,
    # liked_videos) run into the thousands and would be loaded on every call.
    user = await db.users.find_one(
        {"_id": ObjectId(user_id)},
        {relationship_type.value: 1},
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Get the appropriate relationship list based on type
    relationship_ids = user.get(relationship_type.value, [])

    if not relationship_ids:
        return []

    term = (q or "").strip()
    if term:
        # Let MongoDB do the filtering: matching in the caller would mean
        # sending the whole list over just to throw most of it away.
        # `_id: {$in: ...}` uses the primary key index, so this reads only
        # this person's own followers, never the whole users collection.
        # The term is escaped: a raw pattern from a caller can be built to
        # burn CPU for a long time.
        pattern = {"$regex": re.escape(term), "$options": "i"}
        cursor = (
            db.users.find(
                {"_id": {"$in": relationship_ids}, "is_active": True,
                 "$or": [{"username": pattern}, {"display_name": pattern}]},
                {"_id": 1},
            )
            .sort("username", 1)
            .skip(skip)
            .limit(limit)
        )
        relationship_ids = [doc["_id"] async for doc in cursor]
        if not relationship_ids:
            return []
    else:
        # Always paginate so a huge follower list can't be fetched in one call
        relationship_ids = relationship_ids[skip:skip + limit]

    # Get relationship details using the reusable function
    relationships = await get_user_relationships(
        db,
        relationship_ids,
        _parse_object_id(current_user)
    )
    
    return relationships


@router.get("/{user_id}/badges")
async def user_badges(user_id: str):
    """Badges a creator has earned (weekly Top 10, posting streaks), newest first. Public."""
    from app.services import leaderboard
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID")
    return await leaderboard.badges_of(get_database(), ObjectId(user_id))

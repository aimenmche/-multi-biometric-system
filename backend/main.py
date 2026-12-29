import hashlib
import logging
import os
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, status, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import engine, get_db, Base
from models import User, BiometricData, AttendanceLog, AdminAction, UserRole, SystemSetting
from schemas import (
    UserCreate, UserLogin, UserResponse, Token,
    BiometricRegister, BiometricLogin,
    AttendanceRecord, AttendanceResponse,
    AttendanceListResponse, UserListResponse,
    ThresholdSettings,
)
from auth import (
    hash_password, verify_password, create_access_token,
    get_current_user, require_admin, DUMMY_PASSWORD_HASH,
)
from encryption import encrypt_biometric_template, decrypt_biometric_template
from face_recognition_module import (
    detect_face, generate_face_embedding, compare_face_embeddings,
)
from fingerprint_module import (
    extract_fingerprint_features, match_fingerprint_templates,
)
from attendance import (
    log_attendance, get_user_attendance, get_all_attendance,
    get_attendance_summary, has_checked_in_today,
    ALLOWED_METHODS, ALLOWED_STATUSES,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Multi-Biometric Identity Verification System",
    description="A complete biometric authentication system with face and fingerprint recognition",
    version="1.0.0",
)

_default_origins = "http://localhost:8000,http://127.0.0.1:8000"
allowed_origins = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", _default_origins).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

frontend_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")
if os.path.exists(frontend_dir):
    app.mount("/static", StaticFiles(directory=frontend_dir), name="frontend")


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    value = _as_utc(dt)
    return value.isoformat() if value is not None else None


def _user_to_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        created_at=_as_utc(user.created_at),
    )


DEFAULT_FACE_THRESHOLD = 0.4
DEFAULT_FINGERPRINT_THRESHOLD = 0.75


def _get_thresholds(db: Session) -> tuple:
    face_t = DEFAULT_FACE_THRESHOLD
    fp_t = DEFAULT_FINGERPRINT_THRESHOLD
    try:
        rows = db.query(SystemSetting).filter(
            SystemSetting.key.in_(["face_threshold", "fingerprint_threshold"])
        ).all()
        for row in rows:
            try:
                val = float(row.value)
                if row.key == "face_threshold" and 0 < val <= 2.0:
                    face_t = val
                elif row.key == "fingerprint_threshold" and 0 < val <= 1.0:
                    fp_t = val
            except (TypeError, ValueError):
                continue
    except Exception as exc:
        logger.warning(f"Could not load thresholds from DB, using defaults: {exc}")
    return face_t, fp_t


def _biometric_already_enrolled(
    db: Session, biometric_type: str, template: str, exclude_user_id: int
) -> bool:
    face_t, fp_t = _get_thresholds(db)
    rows = (
        db.query(BiometricData)
        .filter(
            BiometricData.biometric_type == biometric_type,
            BiometricData.user_id != exclude_user_id,
        )
        .all()
    )
    for row in rows:
        try:
            stored_template = decrypt_biometric_template(row.encrypted_template)
            if biometric_type == "face":
                is_match, _ = compare_face_embeddings(template, stored_template, face_t)
            else:
                is_match, _ = match_fingerprint_templates(stored_template, template, fp_t)
            if is_match:
                return True
        except Exception as exc:
            logger.warning(f"Could not compare biometric row {row.id}: {exc}")
            continue
    return False


@app.get("/api/health")
def health_check():
    return {"status": "healthy", "system": "Multi-Biometric Identity Verification System"}


@app.post("/api/register", response_model=Token, status_code=status.HTTP_201_CREATED)
def register_user(user_data: UserCreate, db: Session = Depends(get_db)):
    username = user_data.username.strip()
    email = user_data.email.strip().lower()
    existing = db.query(User).filter(
        (User.username == username) | (User.email == email)
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered",
        )

    # Public registration never grants admin privileges; only an existing admin
    # can promote a user via /admin/users/{id}/role.
    user = User(
        username=username,
        email=email,
        hashed_password=hash_password(user_data.password),
        full_name=user_data.full_name,
        role=UserRole.STUDENT.value,
        is_active=1,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered",
        )
    db.refresh(user)

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role})
    return Token(
        access_token=access_token,
        token_type="bearer",
        user=_user_to_response(user),
    )


@app.post("/api/login", response_model=Token)
def login_user(login_data: UserLogin, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == login_data.username).first()
    password_ok = verify_password(
        login_data.password,
        user.hashed_password if user else DUMMY_PASSWORD_HASH,
    )
    if not user or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role})
    return Token(
        access_token=access_token,
        token_type="bearer",
        user=_user_to_response(user),
    )


@app.post("/api/register-biometric")
def register_biometric(
    biometric: BiometricRegister,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.id != biometric.user_id and current_user.role != UserRole.ADMIN.value:
        raise HTTPException(status_code=403, detail="Not authorized")

    user = db.query(User).filter(User.id == biometric.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if biometric.biometric_type == "face":
        face_detected, msg = detect_face(biometric.template_data)
        if not face_detected:
            raise HTTPException(status_code=400, detail=f"Face detection failed: {msg}")
        embedding, error = generate_face_embedding(biometric.template_data)
        if error:
            raise HTTPException(status_code=400, detail=f"Embedding failed: {error}")
        template_to_store = embedding
    elif biometric.biometric_type == "fingerprint":
        features, error = extract_fingerprint_features(biometric.template_data)
        if error:
            raise HTTPException(status_code=400, detail=f"Fingerprint extraction failed: {error}")
        template_to_store = features
    else:
        raise HTTPException(status_code=400, detail="Invalid biometric type. Use 'face' or 'fingerprint'")

    # Reject duplicate enrollments so two accounts cannot share a biometric and
    # hijack each other's biometric login.
    if _biometric_already_enrolled(
        db, biometric.biometric_type, template_to_store, user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This {biometric.biometric_type} is already registered to another user",
        )

    template_hash = hashlib.sha256(template_to_store.encode("utf-8")).hexdigest()
    encrypted = encrypt_biometric_template(template_to_store)

    existing = db.query(BiometricData).filter(
        BiometricData.user_id == biometric.user_id,
        BiometricData.biometric_type == biometric.biometric_type,
    ).first()

    if existing:
        existing.encrypted_template = encrypted
        existing.template_hash = template_hash
    else:
        bio_entry = BiometricData(
            user_id=biometric.user_id,
            biometric_type=biometric.biometric_type,
            encrypted_template=encrypted,
            template_hash=template_hash,
        )
        db.add(bio_entry)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not save biometric data")
    return {
        "message": f"{biometric.biometric_type} biometric data registered successfully",
        "biometric_type": biometric.biometric_type,
    }


@app.post("/api/login-face", response_model=Token)
def login_with_face(
    face_data: BiometricLogin,
    db: Session = Depends(get_db),
):
    if face_data.biometric_type != "face":
        raise HTTPException(status_code=400, detail="Invalid biometric type. Expected 'face'")

    face_detected, msg = detect_face(face_data.template_data)
    if not face_detected:
        raise HTTPException(status_code=400, detail=f"Face detection failed: {msg}")

    new_embedding, error = generate_face_embedding(face_data.template_data)
    if error:
        raise HTTPException(status_code=400, detail=f"Embedding failed: {error}")

    # Only compare against active users so a deactivated user's biometric cannot
    # shadow another active user's login.
    stored_templates = (
        db.query(BiometricData)
        .join(User, BiometricData.user_id == User.id)
        .filter(BiometricData.biometric_type == "face", User.is_active == 1)
        .all()
    )

    best_match = None
    best_distance = float("inf")

    face_threshold, _ = _get_thresholds(db)
    for stored in stored_templates:
        try:
            stored_embedding = decrypt_biometric_template(stored.encrypted_template)
            is_match, distance = compare_face_embeddings(new_embedding, stored_embedding, face_threshold)
            if is_match and isinstance(distance, (int, float)) and distance < best_distance:
                best_distance = float(distance)
                best_match = stored
        except Exception as e:
            logger.warning(f"Error comparing face with user {stored.user_id}: {e}")
            continue

    if best_match is None:
        raise HTTPException(status_code=401, detail="Face not recognized")

    user = db.query(User).filter(User.id == best_match.user_id, User.is_active == 1).first()
    if not user:
        raise HTTPException(status_code=401, detail="Face not recognized")

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role})
    return Token(
        access_token=access_token,
        token_type="bearer",
        user=_user_to_response(user),
    )


@app.post("/api/login-fingerprint", response_model=Token)
def login_with_fingerprint(
    fp_data: BiometricLogin,
    db: Session = Depends(get_db),
):
    if fp_data.biometric_type != "fingerprint":
        raise HTTPException(
            status_code=400, detail="Invalid biometric type. Expected 'fingerprint'"
        )

    new_features, error = extract_fingerprint_features(fp_data.template_data)
    if error:
        raise HTTPException(status_code=400, detail=f"Fingerprint extraction failed: {error}")

    stored_templates = (
        db.query(BiometricData)
        .join(User, BiometricData.user_id == User.id)
        .filter(BiometricData.biometric_type == "fingerprint", User.is_active == 1)
        .all()
    )

    best_match = None
    best_score = 0.0

    _, fp_threshold = _get_thresholds(db)
    for stored in stored_templates:
        try:
            stored_features = decrypt_biometric_template(stored.encrypted_template)
            is_match, score = match_fingerprint_templates(stored_features, new_features, fp_threshold)
            if is_match and isinstance(score, (int, float)) and score > best_score:
                best_score = float(score)
                best_match = stored
        except Exception as e:
            logger.warning(f"Error comparing fingerprint with user {stored.user_id}: {e}")
            continue

    if best_match is None:
        raise HTTPException(status_code=401, detail="Fingerprint not recognized")

    user = db.query(User).filter(User.id == best_match.user_id, User.is_active == 1).first()
    if not user:
        raise HTTPException(status_code=401, detail="Fingerprint not recognized")

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role})
    return Token(
        access_token=access_token,
        token_type="bearer",
        user=_user_to_response(user),
    )


@app.get("/api/profile", response_model=UserResponse)
def get_profile(current_user: User = Depends(get_current_user)):
    return _user_to_response(current_user)


@app.get("/api/profile/biometrics")
def get_biometrics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    biometrics = db.query(BiometricData).filter(
        BiometricData.user_id == current_user.id
    ).all()
    return [
        {
            "id": b.id,
            "biometric_type": b.biometric_type,
            "created_at": _iso_utc(b.created_at),
        }
        for b in biometrics
    ]


@app.post("/api/attendance/log")
def record_attendance(
    record: AttendanceRecord,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if record.method not in ALLOWED_METHODS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid attendance method. Allowed: {sorted(ALLOWED_METHODS)}",
        )
    if record.status not in ALLOWED_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid attendance status. Allowed: {sorted(ALLOWED_STATUSES)}",
        )

    user_id = record.user_id
    if current_user.role != UserRole.ADMIN.value:
        user_id = current_user.id
        if record.status != "present":
            raise HTTPException(
                status_code=403,
                detail="Only admins can record non-present attendance status",
            )

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if has_checked_in_today(db, user_id):
        raise HTTPException(status_code=400, detail="Already checked in today")

    try:
        attendance = log_attendance(
            db=db,
            user_id=user_id,
            method=record.method,
            status=record.status,
            ip_address=None,
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Already checked in today")
    return {
        "message": "Attendance recorded successfully",
        "attendance_id": attendance.id,
        "timestamp": _iso_utc(attendance.timestamp),
    }


@app.get("/api/attendance/my", response_model=AttendanceListResponse)
def my_attendance(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    records = get_user_attendance(db, current_user.id, limit)
    return AttendanceListResponse(
        records=[
            AttendanceResponse(
                id=r.id,
                user_id=r.user_id,
                timestamp=_as_utc(r.timestamp),
                method=r.method,
                status=r.status,
            )
            for r in records
        ],
        total=len(records),
        checked_in_today=has_checked_in_today(db, current_user.id),
    )


@app.get("/api/attendance/summary")
def attendance_summary(
    date_str: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    filter_date = None
    if date_str:
        try:
            filter_date = date.fromisoformat(date_str)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    summary = get_attendance_summary(db, filter_date)
    return summary


@app.get("/admin/biometrics/summary")
def admin_biometric_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    total = db.query(func.count(BiometricData.id)).scalar() or 0
    return {"total": int(total)}


@app.get("/admin/settings", response_model=ThresholdSettings)
def admin_get_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    face_t, fp_t = _get_thresholds(db)
    return ThresholdSettings(face_threshold=face_t, fingerprint_threshold=fp_t)


@app.put("/admin/settings", response_model=ThresholdSettings)
def admin_update_settings(
    settings: ThresholdSettings,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    values = {
        "face_threshold": str(settings.face_threshold),
        "fingerprint_threshold": str(settings.fingerprint_threshold),
    }
    for key, value in values.items():
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row:
            row.value = value
        else:
            db.add(SystemSetting(key=key, value=value))

    action = AdminAction(
        admin_id=current_user.id,
        action="update_settings",
        target_user_id=None,
        details=(
            f"Updated thresholds: face={settings.face_threshold}, "
            f"fingerprint={settings.fingerprint_threshold}"
        ),
    )
    db.add(action)
    db.commit()
    return settings


@app.get("/admin/users", response_model=UserListResponse)
def admin_list_users(
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = db.query(User)
    if search:
        query = query.filter(
            (User.username.ilike(f"%{search}%")) |
            (User.full_name.ilike(f"%{search}%")) |
            (User.email.ilike(f"%{search}%"))
        )
    users = query.order_by(User.created_at.desc()).all()
    return UserListResponse(
        users=[_user_to_response(u) for u in users],
        total=len(users),
    )


@app.get("/admin/users/{user_id}", response_model=UserResponse)
def admin_get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_to_response(user)


@app.put("/admin/users/{user_id}/toggle-status")
def admin_toggle_user_status(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot deactivate yourself")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.is_active = 0 if user.is_active else 1

    action = AdminAction(
        admin_id=current_user.id,
        action="toggle_user_status",
        target_user_id=user_id,
        details=f"User {'activated' if user.is_active else 'deactivated'}: {user.username}",
    )
    db.add(action)
    db.commit()

    return {
        "message": f"User {'activated' if user.is_active else 'deactivated'}",
        "user_id": user_id,
        "is_active": user.is_active,
    }


@app.get("/admin/attendance", response_model=AttendanceListResponse)
def admin_attendance(
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    records = get_all_attendance(db, limit)
    return AttendanceListResponse(
        records=[
            AttendanceResponse(
                id=r.id,
                user_id=r.user_id,
                timestamp=_as_utc(r.timestamp),
                method=r.method,
                status=r.status,
            )
            for r in records
        ],
        total=len(records),
    )


@app.get("/admin/actions")
def admin_get_actions(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    actions = (
        db.query(AdminAction)
        .order_by(AdminAction.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": a.id,
            "admin_id": a.admin_id,
            "action": a.action,
            "target_user_id": a.target_user_id,
            "details": a.details,
            "created_at": _iso_utc(a.created_at),
        }
        for a in actions
    ]


@app.put("/admin/users/{user_id}/role")
def admin_change_role(
    user_id: int,
    new_role: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot change your own role")

    if new_role not in [UserRole.ADMIN.value, UserRole.STUDENT.value]:
        raise HTTPException(status_code=400, detail="Invalid role")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    old_role = user.role
    user.role = new_role

    action = AdminAction(
        admin_id=current_user.id,
        action="change_role",
        target_user_id=user_id,
        details=f"Role changed from {old_role} to {new_role} for user: {user.username}",
    )
    db.add(action)
    db.commit()

    return {"message": f"Role updated to {new_role}", "user_id": user_id, "new_role": new_role}


@app.delete("/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    username = user.username
    db.query(BiometricData).filter(BiometricData.user_id == user_id).delete()
    db.query(AttendanceLog).filter(AttendanceLog.user_id == user_id).delete()
    db.delete(user)

    action = AdminAction(
        admin_id=current_user.id,
        action="delete_user",
        target_user_id=user_id,
        details=f"Deleted user: {username}",
    )
    db.add(action)
    db.commit()

    return {"message": "User deleted successfully"}


if __name__ == "__main__":
    import uvicorn

    reload_enabled = os.getenv("RELOAD", "").strip().lower() in ("1", "true", "yes")
    uvicorn.run(
        "main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=reload_enabled,
    )

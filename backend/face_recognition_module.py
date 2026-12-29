import cv2
import numpy as np
import base64
import binascii
import logging

logger = logging.getLogger(__name__)

USE_DEEPFACE = False
try:
    from deepface import DeepFace
    USE_DEEPFACE = True
    logger.info("DeepFace available - using Facenet embeddings")
except ImportError:
    logger.info("DeepFace not installed - using OpenCV fallback (less accurate)")

FALLBACK_GRID_SIZE = 32
FALLBACK_MARGIN = 0.15
MAX_IMAGE_PIXELS = 12_000_000
# Valid cosine distance is in [0, 2]; 2.0 is returned for unusable comparisons.
INVALID_EMBEDDING_DISTANCE = 2.0

face_cascade = None
try:
    cascade_cls = getattr(cv2, "CascadeClassifier", None)
    if cascade_cls is None:
        logger.warning("cv2.CascadeClassifier unavailable (unsupported OpenCV version)")
    else:
        face_cascade = cascade_cls(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        if face_cascade.empty():
            face_cascade = None
            logger.warning("Haar cascade file not found")
        else:
            logger.info("OpenCV face detector loaded")
except Exception as e:
    logger.warning(f"Could not load face cascade: {e}")
    face_cascade = None


def _load_image_from_base64(image_b64: str) -> np.ndarray:
    try:
        if not isinstance(image_b64, str) or not image_b64.strip():
            return None
        payload = image_b64.strip()
        if payload.startswith("data:") and "," in payload:
            payload = payload.split(",", 1)[1]
        # Ignore line wrapping whitespace commonly present in base64 payloads.
        compact = "".join(payload.split())
        image_data = base64.b64decode(compact, validate=True)
        if not image_data:
            return None
        np_arr = np.frombuffer(image_data, np.uint8)
        img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
        if img is None or img.size == 0:
            return None
        if img.shape[0] * img.shape[1] > MAX_IMAGE_PIXELS:
            logger.warning("Rejected oversized face image")
            return None
        return img
    except (binascii.Error, ValueError, TypeError) as e:
        logger.debug(f"Error decoding base64 image: {e}")
        return None
    except Exception as e:
        logger.error(f"Error decoding base64 image: {e}")
        return None


def _detect_faces(gray: np.ndarray):
    if face_cascade is None:
        return None
    gray_eq = cv2.equalizeHist(gray)
    return face_cascade.detectMultiScale(
        gray_eq, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80)
    )


def detect_face(image_b64: str) -> tuple:
    img = _load_image_from_base64(image_b64)
    if img is None:
        return False, "Invalid image data"

    if face_cascade is None:
        return False, "Face detector not initialized (missing cascade file)"

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = _detect_faces(gray)
    if faces is None or len(faces) == 0:
        return False, "No face detected in image"

    return True, faces


def _extract_face_region(image_b64: str) -> np.ndarray:
    img = _load_image_from_base64(image_b64)
    if img is None:
        return None

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = _detect_faces(gray)
    if faces is None or len(faces) == 0:
        return None

    # Use the largest detected face and include a small margin so minor bounding
    # box jitter between captures does not misalign the descriptor.
    x, y, w, h = max(faces, key=lambda f: int(f[2]) * int(f[3]))
    height, width = gray.shape[:2]
    mx, my = int(w * FALLBACK_MARGIN), int(h * FALLBACK_MARGIN)
    x0, y0 = max(0, int(x) - mx), max(0, int(y) - my)
    x1, y1 = min(width, int(x) + int(w) + mx), min(height, int(y) + int(h) + my)
    if x1 <= x0 or y1 <= y0:
        return None

    # Keep raw grayscale values here (not histogram-equalized pixels): downstream
    # mean-centering + L2 normalization gives contrast/brightness invariance and
    # avoids amplifying sensor noise in flat regions.
    face_roi = gray[y0:y1, x0:x1]
    return cv2.resize(
        face_roi,
        (FALLBACK_GRID_SIZE, FALLBACK_GRID_SIZE),
        interpolation=cv2.INTER_AREA,
    )


def _generate_fallback_embedding(image_b64: str) -> tuple:
    face = _extract_face_region(image_b64)
    if face is None:
        return None, "Could not extract face region"

    vector = face.astype(np.float64).ravel()
    vector = vector - vector.mean()
    norm = np.linalg.norm(vector)
    if norm < 1e-6:
        return None, "Face region lacks contrast features"
    vector = vector / norm
    embedding_str = ",".join(f"{v:.6f}" for v in vector)
    return embedding_str, None


def generate_face_embedding(image_b64: str) -> tuple:
    if USE_DEEPFACE:
        try:
            img = _load_image_from_base64(image_b64)
            if img is None:
                return None, "Invalid image data"

            embedding = DeepFace.represent(
                img_path=img,
                model_name="Facenet",
                enforce_detection=True,
                detector_backend="opencv",
                align=True,
            )
            if embedding and len(embedding) > 0:
                emb_vector = embedding[0]["embedding"]
                emb_str = ",".join(str(v) for v in emb_vector)
                return emb_str, None
            return None, "Could not generate embedding"
        except Exception as e:
            logger.warning(f"DeepFace failed, falling back: {e}")
            return _generate_fallback_embedding(image_b64)
    else:
        return _generate_fallback_embedding(image_b64)


def _parse_embedding(embedding_str) -> np.ndarray:
    if not isinstance(embedding_str, str) or not embedding_str.strip():
        raise ValueError("Empty embedding")
    values = [float(part) for part in embedding_str.split(",")]
    arr = np.array(values, dtype=np.float64)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        raise ValueError("Embedding contains non-finite values")
    return arr


def compare_face_embeddings(embedding1_str: str, embedding2_str: str, threshold: float = 0.4) -> tuple:
    """Compare two face embeddings, returning ``(is_match, distance)``.

    Distance is always a finite float (cosine distance in ``[0, 2]``; ``2.0`` for
    invalid or mismatched embeddings).
    """
    try:
        threshold_val = float(threshold)
        if not np.isfinite(threshold_val):
            threshold_val = 0.4
    except (TypeError, ValueError):
        threshold_val = 0.4

    try:
        v1 = _parse_embedding(embedding1_str)
        v2 = _parse_embedding(embedding2_str)
    except (ValueError, TypeError) as e:
        logger.debug(f"Invalid embedding input: {e}")
        return False, INVALID_EMBEDDING_DISTANCE

    if v1.shape != v2.shape:
        return False, INVALID_EMBEDDING_DISTANCE

    norm1 = float(np.linalg.norm(v1))
    norm2 = float(np.linalg.norm(v2))
    if norm1 <= 0.0 or norm2 <= 0.0:
        return False, INVALID_EMBEDDING_DISTANCE

    similarity = float(np.dot(v1, v2) / (norm1 * norm2))
    similarity = max(-1.0, min(1.0, similarity))
    distance = float(1.0 - similarity)

    is_match = bool(distance < threshold_val)
    return is_match, distance

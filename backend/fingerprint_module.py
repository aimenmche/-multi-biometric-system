import hashlib
import json
import logging

logger = logging.getLogger(__name__)

SIMULATION_MODE = True


def _normalize_code(fingerprint_input: str) -> str:
    """Canonicalize a simulated fingerprint code (trim, case-fold, collapse spaces)."""
    return " ".join(fingerprint_input.strip().casefold().split())


def _extract_shingles(text: str) -> list:
    if len(text) >= 3:
        return sorted({text[i : i + 3] for i in range(len(text) - 2)})
    return sorted(set(text))


def extract_fingerprint_features(fingerprint_b64: str) -> tuple:
    if SIMULATION_MODE:
        if not isinstance(fingerprint_b64, str):
            return None, "Fingerprint input must be a string"
        normalized = _normalize_code(fingerprint_b64)
        if not normalized:
            return None, "Fingerprint code cannot be empty"
        if len(normalized) > 4096:
            return None, "Fingerprint code is too long"

        feature_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        feature_vector = _generate_simulated_minutiae(normalized)
        shingles = _extract_shingles(normalized)
        features = json.dumps({
            "hash": feature_hash,
            "minutiae_count": len(feature_vector),
            "minutiae": feature_vector[:50],
            "shingles": shingles,
        })
        return features, None
    else:
        return None, "Hardware fingerprint scanner not available"


def _generate_simulated_minutiae(seed_data: str) -> list:
    seed_hash = hashlib.sha256(seed_data.encode("utf-8")).hexdigest()
    minutiae = []
    for i in range(0, 100):
        x = (int(seed_hash[i % 64], 16) * 10 + i * 7) % 256
        y = (int(seed_hash[(i + 1) % 64], 16) * 10 + i * 13) % 256
        angle = (int(seed_hash[(i + 2) % 64], 16) * 22) % 360
        minutiae.append({"x": x, "y": y, "angle": angle, "type": "ridge_ending" if i % 2 == 0 else "bifurcation"})
    return minutiae


def _shingle_similarity(stored: dict, new: dict) -> float:
    a = stored.get("shingles")
    b = new.get("shingles")
    if isinstance(a, list) and isinstance(b, list) and a and b:
        set_a, set_b = set(a), set(b)
        denom = len(set_a) + len(set_b)
        if denom == 0:
            return 0.0
        return (2.0 * len(set_a & set_b)) / denom
    return 0.0


def _minutiae_similarity(stored: dict, new: dict) -> float:
    stored_min = stored.get("minutiae", [])
    new_min = new.get("minutiae", [])
    matches = 0
    for sp in stored_min:
        for np_pt in new_min:
            dx = sp["x"] - np_pt["x"]
            dy = sp["y"] - np_pt["y"]
            if (dx * dx + dy * dy) < 25:
                matches += 1
                break

    total = max(len(stored_min), len(new_min))
    return matches / total if total > 0 else 0.0


def match_fingerprint_templates(stored_template: str, new_template: str, threshold: float = 0.75) -> tuple:
    """Match two stored fingerprint templates.

    Returns ``(is_match, score)`` with a finite ``score`` in ``[0, 1]``.

    Previously SHA-256 hex digests were compared character-by-character with
    Hamming distance, which produced ~0.06 random noise for every input and never
    matched non-identical strings. Similarity is now computed from local feature
    (shingle/minutiae) overlap. Authentication decisions additionally require
    exact canonical template identity so near-identical codes (e.g. differing by
    one character) cannot cross-authenticate between different people.
    """
    try:
        stored = json.loads(stored_template)
        new = json.loads(new_template)
        if not isinstance(stored, dict) or not isinstance(new, dict):
            return False, 0.0

        stored_hash = stored.get("hash", "")
        new_hash = new.get("hash", "")
        if not isinstance(stored_hash, str) or not isinstance(new_hash, str):
            return False, 0.0
        if not stored_hash or not new_hash:
            return False, 0.0

        if SIMULATION_MODE:
            similarity = _shingle_similarity(stored, new)
        else:
            similarity = _minutiae_similarity(stored, new)

        same_identity = stored_hash == new_hash
        score = 1.0 if same_identity else min(1.0, max(0.0, float(similarity)))
        threshold_val = float(threshold)
        is_match = bool(same_identity and score >= threshold_val)
        return is_match, float(score)
    except Exception as e:
        logger.error(f"Fingerprint matching error: {e}")
        return False, 0.0

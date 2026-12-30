from django.core import signing

PRODUCT_REF_SALT = "product-url-reference"


class InvalidProductReference(signing.BadSignature):
    """Raised when a signed product reference is invalid, tampered with, or malformed."""


def generate_product_ref(product_id):
    """
    Generate a deterministic, tamper-resistant signed reference for an internal product ID
    using Django's built-in cryptographic signing (not encryption).
    """
    if product_id is None or isinstance(product_id, bool):
        raise ValueError("product_id must be a valid integer")
    try:
        pid = int(product_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("product_id must be a valid integer") from exc
    if pid <= 0:
        raise ValueError("product_id must be a positive integer")
    return signing.Signer(salt=PRODUCT_REF_SALT).sign_object(pid)


def resolve_product_ref(product_ref):
    """
    Validate a signed product reference and extract the internal product ID.
    Raises InvalidProductReference on invalid signatures or malformed values.
    """
    if not isinstance(product_ref, str):
        raise InvalidProductReference("Malformed product reference")
    cleaned = product_ref.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise InvalidProductReference("Malformed product reference")
    try:
        value = signing.Signer(salt=PRODUCT_REF_SALT).unsign_object(cleaned)
    except signing.BadSignature:
        try:
            value = signing.loads(cleaned, salt=PRODUCT_REF_SALT)
        except signing.BadSignature as exc:
            raise InvalidProductReference("Invalid product reference signature") from exc
        except Exception as exc:
            raise InvalidProductReference("Malformed product reference") from exc
    except Exception as exc:
        raise InvalidProductReference("Malformed product reference") from exc

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidProductReference("Invalid product reference payload")
    return value

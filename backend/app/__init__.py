"""Local document processing API."""
try:
    from PIL import Image as _Image
except ImportError:
    pass
else:
    _Image.MAX_IMAGE_PIXELS = None

"""Local document processing API."""
import warnings

# openpyxl이 저장할 때 버릴 확장 서식(드롭다운 등)을 알리는 경고. 콘솔은 원본을 읽기만 한다.
warnings.filterwarnings("ignore", message=r".* extension is not supported and will be removed", category=UserWarning, module=r"openpyxl\.")

try:
    from PIL import Image as _Image
except ImportError:
    pass
else:
    _Image.MAX_IMAGE_PIXELS = None

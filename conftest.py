import warnings
from bs4 import XMLParsedAsHTMLWarning
from dotenv import load_dotenv

# Load .env so all tests can access API keys without calling load_dotenv() individually
load_dotenv()

# Suppress BeautifulSoup's warning when lxml parses EDGAR's iXBRL documents
# (which are XML served with a .htm extension and parsed as HTML by design).
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

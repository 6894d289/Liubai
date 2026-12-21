"""Keep python -m app as an alias for the Web workbench."""
from multiprocessing import freeze_support

from .web.__main__ import main


if __name__ == "__main__":
    freeze_support()
    main()

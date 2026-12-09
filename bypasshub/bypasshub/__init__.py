from importlib.metadata import version, metadata

try:
    __version__ = version(__package__)
    __homepage__ = metadata(__package__)["Project-URL"].split()[-1]
except Exception:
    __version__ = "0.0.0"
    __homepage__ = ""

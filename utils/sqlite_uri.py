"""SQLite address of a file, also when the application folder is on a network share."""


def sqlite_uri(path, options=""):
    """Path.as_uri() puts the server name where SQLite accepts none, so move it into the path."""
    uri = path.as_uri()
    if not uri.startswith("file:///"):
        uri = "file:////" + uri[len("file://"):]
    return uri + options

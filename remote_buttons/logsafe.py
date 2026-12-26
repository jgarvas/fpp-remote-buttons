"""Keeps people's link codes out of the plugin's log (FPP plugin guidelines 14.4).

A link code is a long random string in the page's address. Flask and waitress put the address in
their error messages, so every log line, and any error's traceback, has such strings replaced."""
import logging
import re

CODE = re.compile(r"[A-Za-z0-9_-]{32,}")   # link codes are 43 characters; nothing that short is touched


def hide(text):
    return CODE.sub("<link>", text)


class HideLinks(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        if hide(message) != message:
            record.msg, record.args = hide(message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = hide(logging.Formatter().formatException(record.exc_info))
        if record.exc_text:
            record.exc_text = hide(record.exc_text)
        return True

"""Remote Buttons: safe, passwordless show buttons for invited people, run on the FPP itself."""

__all__ = ["create_app"]


def __getattr__(name):
    # Loaded only when asked for: the settings page's status checks (python3 -m remote_buttons.tsctl
    # and the like) start this package too, and importing Flask took most of their time on a Pi.
    if name == "create_app":
        from .web import create_app
        return create_app
    raise AttributeError(name)

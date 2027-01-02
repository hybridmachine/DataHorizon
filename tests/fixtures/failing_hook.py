"""Fails in the way that A1 names, after it has made an edit of its own."""
import os


def on_change(context, changes):
    context.set("Sheet1!D1", "part of the edit")
    how = context.value("Sheet1!A1")
    if how == "raise":
        raise ValueError("Not allowed here")
    if how == "timeout":
        while True:
            pass
    if how == "exit":
        os._exit(7)
    if how == "context":
        try:
            context.value("Sheet1!ZZZZZ1")
        except RuntimeError:
            pass

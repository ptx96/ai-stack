#!/bin/sh
# Open a URL in the host browser through the session portal.
# The container has no browser installed; xdg-open calls this via $BROWSER.
exec busctl --user call org.freedesktop.portal.Desktop \
  /org/freedesktop/portal/desktop org.freedesktop.portal.OpenURI \
  OpenURI ssa{sv} "" "$1" 0 >/dev/null

#!/bin/bash
export REPO="Klingstil/gmx-mailmanager"
export SETUP_CODE="EIGENER-LANGER-CODE"
export DOMAIN=""
export SRC=/root/mm
mkdir -p $SRC
curl -fsSL --retry 5 "https://codeload.github.com/$REPO/tar.gz/HEAD" | tar xz --strip-components=1 -C $SRC
bash $SRC/deploy/install.sh >/var/log/mailmanager-install.log 2>&1

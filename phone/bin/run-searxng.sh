#!/data/data/com.termux/files/usr/bin/bash
export PREFIX=/data/data/com.termux/files/home/../usr HOME=/data/data/com.termux/files/home
export PATH=$HOME/bin:$PREFIX/bin:/system/bin LD_LIBRARY_PATH=$PREFIX/lib TMPDIR=$PREFIX/tmp LANG=en_US.UTF-8
export SEARXNG_SETTINGS_PATH=/data/data/com.termux/files/home/opt/searxng/settings.yml
cd /data/data/com.termux/files/home/opt/searxng-src
exec $HOME/opt/searxng-venv/bin/python -m searx.webapp

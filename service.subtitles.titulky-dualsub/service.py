# -*- coding: utf-8 -*-
import sys
import xbmcplugin

try:
    from resources.lib.combined_downloader import CombinedSubtitleDownloader

    CombinedSubtitleDownloader().handle_action()
finally:
    # The subtitle dialog waits for the end of the list even when something failed
    xbmcplugin.endOfDirectory(int(sys.argv[1]))

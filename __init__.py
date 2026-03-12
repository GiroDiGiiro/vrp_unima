# -*- coding: utf-8 -*-
def classFactory(iface):
    from vrp_unima.vrp_unima_plugin import UVrpPlugin
    return UVrpPlugin(iface)


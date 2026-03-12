# -*- coding: utf-8 -*-

from PyQt5.QtGui import *
from PyQt5.QtWidgets import *

from vrp_unima.UForm.UMainForm import UMainForm
from vrp_unima.UForm.ui import ressources_rc

class UVrpPlugin:
    def __init__(self, iface):
        self.interface = iface


    def initGui(self):
        # Création action pour ouvrir etape1_dialog
        self.action1 = QAction(QIcon(":/Icon/icon/icon.png"), u"Trouver Le Chemin Optimal", self.interface.mainWindow())
        self.action1.triggered.connect(self.gereaction1)

        # Création menu du plugin pour ouvrir les dialogs
        self.menu_unima_routing_problem = QMenu(u"Unima - Routing Problem")
        self.menu_unima_routing_problem.setIcon(QIcon(":/Icon/icon/icon.png"))
        self.menu_unima_routing_problem.addAction(self.action1)

        self.interface.pluginMenu().addMenu(self.menu_unima_routing_problem)

        # Création toolbar du plugin pour ouvrir les dialogs
        self.toolbar_unima_routing_problem = self.interface.addToolBar(u"Unima - Routing Problem");
        self.toolbar_unima_routing_problem.setObjectName("barreOutilUnimaRoutingProblem")
        self.toolbar_unima_routing_problem.addAction(self.action1)

    def unload(self):
        self.interface.mainWindow().menuBar().removeAction(self.menu_unima_routing_problem.menuAction())
        self.interface.mainWindow().removeToolBar(self.toolbar_unima_routing_problem)

    # Ouverture de la classe Etape1_dialog depuis le fichier etape1_dialog
    def gereaction1(self):
        dlg = UMainForm(self.interface)
        dlg.show()
        result = dlg.exec_()
        if result:
            pass

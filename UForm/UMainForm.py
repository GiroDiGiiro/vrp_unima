import os.path

from PyQt5.QtWidgets import QDialog, QButtonGroup, QFileDialog , QApplication
from qgis.PyQt import QtGui
from qgis.core import QgsMapLayerType, QgsCoordinateTransform, QgsProject, QgsCoordinateReferenceSystem, QgsPointXY, \
    QgsApplication, QgsFeatureRequest
from vrp_unima.UCore.UVrpTask import UVrpTask
from vrp_unima.UForm.ui.main_form import Ui_main_form


class UMainForm(QDialog, Ui_main_form):
    """
    Fenêtre principale de l'application.
    Permet à l'utilisateur de :
        - Saisir les Datas :

            - Couche de point
            - Hamp "demand" [Optionnel]
            - Le Point Home

            - L'origine de la matrice
                - Haversine
                - OSRM
                - Réseau Qgis:
                    - Couche Réseau
                    - Champs Vitesse
                    - Champs Direction

        - Choisir les parametres de calculs:
            - Mode du Solver:
                - tsp-path
                - tsp-loop
                - vrp-dist
                - vrp-loops
                - vrp-maxpoints

            - Paramètres du Solver:
                - Nb de loop
                - Nb de point
                - Nb de Km
                - Temps limites de traitements

        - Choisir les sorties:
            - CSV
            - Couche Qgis en mémoire
            - fichier txt avec les itinéraire au format GoogleMaps
            - Garder une trace des fichiers de traitements
                - Matrice.csv
                - Points.csv
                - Fichier de statuts en json

        - Choisir le répertoire de destinations

    """

    def __init__(self, interface, parent=None):
        super().__init__(parent)
        self.setupUi(self)
        self.interface = interface

        self.home_coord_2154 = (383970.199, 6571120.930)
        self.home_pt_x = None
        self.home_pt_y = None
        self.manager = None

        self.finish_ui()


    def finish_ui(self):
        self.frame_qgis_reseau.hide()
        self.cb_label.setEnabled(False)
        self.rbgroup_matrix = QButtonGroup()
        self.rbgroup_matrix.addButton(self.rb_harversine, 1)
        self.rbgroup_matrix.addButton(self.rb_osmr, 2)
        self.rbgroup_matrix.addButton(self.rb_qgis, 3)
        self.populate_cb_pt()
        self.write_le_home()

        # PAge 2
        self.frame_tsp_path.setVisible(False)
        self.frame_vrp_dist.setVisible(False)
        self.frame_vrp_loops.setVisible(False)
        self.frame_vrp_maxpoints.setVisible(False)

        self.rbgroup_mode = QButtonGroup()
        self.rbgroup_mode.addButton(self.rb_tsp_path, 1)
        self.rbgroup_mode.addButton(self.rb_tsp_loop, 2)
        self.rbgroup_mode.addButton(self.rb_vrp_dist, 3)
        self.rbgroup_mode.addButton(self.rb_vrp_loops, 4)
        self.rbgroup_mode.addButton(self.rb_vrp_maxpoints, 5)

        self.rbgroup_tsp_path = QButtonGroup()
        self.rbgroup_tsp_path.addButton(self.rb_home_to_last, 0)
        self.rbgroup_tsp_path.addButton(self.rb_last_to_home, 1)

        self.pb_run.pressed.connect(self.on_pb_run)


    def populate_cb_pt(self):
        self.cb_pt.clear()
        layers = [layer for layer in QgsProject.instance().mapLayers().values()
                  if layer.type() == QgsMapLayerType.VectorLayer and layer.geometryType() == 0]
        icon = QtGui.QIcon()
        icon.addPixmap(QtGui.QPixmap(":/Icon/icon/point_layer.svg"), QtGui.QIcon.Normal, QtGui.QIcon.Off)

        for layer in layers:
            self.cb_pt.addItem(icon, layer.name(), layer)

    def get_pt_layer(self):
        layer = self.cb_pt.currentData()

        if not layer:
            raise AttributeError("Pt layer non existent")

        if self.chk_pt_selected_only.isChecked():
            request = QgsFeatureRequest().setFilterFids(layer.selectedFeatureIds())
            layer = layer.materialize(request)

        return layer

    def on_cb_pt_currentIndexChanged(self):
        self.on_chk_label_stateChanged(self.chk_label.isChecked())
        self.on_chk_pt_selected_only_stateChanged(self.chk_pt_selected_only.isChecked())

    def on_chk_pt_selected_only_stateChanged(self, state):
        if state:
            n_features = self.get_pt_layer().featureCount()
            if n_features > 99:
                self.rb_osmr.setEnabled(False)

            else:
                self.rb_osmr.setEnabled(True)

            self.label_pt_selected_only.setText(f"({n_features})")
        else:
            self.rb_osmr.setEnabled(False)
            self.label_pt_selected_only.setText("")

    def on_chk_label_stateChanged(self, state):
        self.cb_label.setEnabled(state)
        if state:
            self.populate_cb_label()
        else:
            self.cb_label.clear()

    def populate_cb_label(self):
        self.cb_label.clear()
        fields = [field for field in self.cb_pt.currentData().fields()]
        for field in fields:
            self.cb_label.addItem(field.name(), field)

    def write_le_home(self):
        prefix = f"({QgsProject.instance().crs().authid()}) : "
        if QgsProject.instance().crs().authid() != 'EPSG:2154':
            temp_transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:2154"),
                                                    QgsProject.instance().crs(), QgsProject.instance())
            home_pt_crs_project = temp_transform.transform(QgsPointXY(self.home_coord_2154[0], self.home_coord_2154[1]))
            self.home_pt_x = home_pt_crs_project.x()
            self.home_pt_y = home_pt_crs_project.y()
        else:
            self.home_pt_x = self.home_coord_2154[0]
            self.home_pt_y = self.home_coord_2154[1]

        self.le_home.setText(f"{prefix}{self.home_pt_x:.3f}, {self.home_pt_y:.3f}")

    def on_rb_qgis_toggled(self, state):
        self.frame_qgis_reseau.setVisible(state)
        if state:
            self.populate_cb_network()

    def populate_cb_network(self):
        self.cb_network.clear()
        layers = [layer for layer in QgsProject.instance().mapLayers().values()
                  if layer.type() == QgsMapLayerType.VectorLayer and layer.geometryType() == 1 and not layer.crs().isGeographic()]
        icon = QtGui.QIcon()
        icon.addPixmap(QtGui.QPixmap(":/Icon/icon/line_layer.svg"), QtGui.QIcon.Normal, QtGui.QIcon.Off)

        for layer in layers:
            self.cb_network.addItem(icon, layer.name(), layer)

    def on_rb_tsp_path_toggled(self, state):
        self.frame_tsp_path.setVisible(state)

    def on_rb_vrp_dist_toggled(self, state):
        self.frame_vrp_dist.setVisible(state)

    def on_rb_vrp_loops_toggled(self, state):
        self.frame_vrp_loops.setVisible(state)

    def on_rb_vrp_maxpoints_toggled(self, state):
        self.frame_vrp_maxpoints.setVisible(state)

    def on_pb_folder_pressed(self):
        folder = QFileDialog.getExistingDirectory(self, "Choisir le dossier d'export des résultat")

        if not folder:
            return  # utilisateur a annulé

        # chemin absolu du dossier sélectionné
        folder = os.path.abspath(folder)
        # se placer dans le dossier

        self.le_path.setText(folder + '/')

    # ── Slots logs ──────────────────────────────────────────────

    def _on_log(self, level: str, msg: str):
        colors = {"info": "#222", "warn": "#e67e00", "error": "#cc0000", "success": "#007a00", "debug": "#848484"}
        label = {"info": "INFO", "warn": "WARNING", "error": "ERROR", "success": "OK", "debug": "DEBUG"}
        color = colors.get(level, "#222")
        str_level = label.get(level, "INFO")
        self.tb_logs.append(f'<span style="color:{color};">[{str_level}] {msg}</span>')
        QApplication.processEvents()

    def on_pb_next_clicked(self):
        self.stackedWidget.setCurrentIndex(1)

    def on_pb_return_clicked(self):
        self.stackedWidget.setCurrentIndex(0)

    def on_pb_return2_clicked(self):
        self.stackedWidget.setCurrentIndex(0)

    def on_pb_run(self):
        self.stackedWidget.setCurrentIndex(2)

        data = {}
        data['layer_point'] = self.get_pt_layer()
        data['field_label'] = self.cb_label.currentData() if self.chk_label.isChecked() else None
        data['home_pt_x'] = self.home_pt_x
        data['home_pt_y'] = self.home_pt_y
        data['matrix_type'] = self.rbgroup_matrix.checkedId()
        if self.rb_qgis.isChecked():
            data['layer_network'] = self.cb_network.currentData()
            data['tolerance'] = self.sp_tolerance.value()
        data['solver_mode'] = self.rbgroup_mode.checkedId()
        if self.rb_tsp_path.isChecked():
            data['mode_info'] = self.rbgroup_tsp_path.currentId()
        elif self.rb_vrp_dist.isChecked():
            data['mode_info'] = self.sp_dist.value() * 1 if self.cb_dist_unit.currentText() == 'm' else int(
                self.sp_dist.value() / 1000)
        elif self.rb_vrp_loops.isChecked():
            data['mode_info'] = self.sp_loop.value()
        elif self.rb_vrp_maxpoints.isChecked():
            data['mode_info'] = self.sp_maxpoints.value()
        else:
            data['mode_info'] = None
        data['duration'] = self.sp_duration.value()
        data['export_path'] = self.le_path.text()
        data['export_csv'] = self.chk_csv.isChecked()
        data['export_memory_layer'] = self.chk_memory_layer.isChecked()
        data['export_maps_txt'] = self.chk_maps_txt.isChecked()
        data['export_logs'] = self.chk_logs.isChecked()

        # Instanciation + connexion des signaux
        self.manager = UVrpTask(data)
        self.manager.log.connect(self._on_log)
        self.manager.progress.connect(self.progressBar.setValue)
        QgsApplication.taskManager().addTask(self.manager)

    def on_pb_close_clicked(self):
        self.close()

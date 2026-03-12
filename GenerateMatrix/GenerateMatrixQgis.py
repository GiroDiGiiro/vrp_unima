from PyQt5.QtCore import QObject, pyqtSignal
from qgis.analysis import (QgsVectorLayerDirector, QgsNetworkDistanceStrategy,
                           QgsGraphBuilder, QgsGraphAnalyzer)
from qgis.core import (QgsVectorLayer, QgsPointXY,
                       QgsProject, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeedback)


class GenerateMatrixQgis(QObject):
    # ── Signaux ───────────────────────────────────────────────────────
    log = pyqtSignal(str, str)
    progress = pyqtSignal(int)

    BIG = 999_999_999  # valeur sentinelle : chemin non atteignable

    def __init__(self, points_list: list[dict], network_layer: QgsVectorLayer, tolerance: int = 50, parent=None):
        super().__init__(parent)
        self.points_list = points_list
        self.network_layer = network_layer
        self.tolerance = tolerance

        self.graph = None
        self.vertex_map = {}

    # ─── Générer le Graph Qgis ─────────────────────────────────────────────────
    def _build_graph(self):


        director = QgsVectorLayerDirector(
            self.network_layer,
            -1, "", "", "",
            QgsVectorLayerDirector.DirectionBoth
        )
        director.addStrategy(QgsNetworkDistanceStrategy())

        network_crs = self.network_layer.crs()

        builder = QgsGraphBuilder(
            network_crs,
            False,  # otfEnabled=False : pas de reprojection interne
            # self.tolerance
            0
        )


        # Reprojeter manuellement les points depuis EPSG:4326 → CRS de la couche réseau
        source_crs = QgsCoordinateReferenceSystem("EPSG:4326")
        transform = QgsCoordinateTransform(source_crs, network_crs, QgsProject.instance())

        pts_to_tie = []
        for pt in self.points_list:
            pt_wgs84 = QgsPointXY(pt["x"], pt["y"])
            pt_proj = transform.transform(pt_wgs84)
            # Sanity check: les coordonnées reprojetées doivent être dans la bbox de la couche réseau
            if not self.network_layer.extent().contains(pt_proj):
                self.log.emit("warning", f"Point {pt['label']} hors de la couche réseau après reprojection: {pt_proj}")
            pts_to_tie.append(pt_proj)


        # makeGraph tie les points au réseau et retourne les coordonnées snappées.
        feedback = QgsFeedback()
        feedback.progressChanged.connect(lambda v: self.progress.emit(int(v)))
        tied_points = director.makeGraph(builder, pts_to_tie, feedback)

        self.graph = builder.graph()

        self.vertex_map = {}
        snapped_ko = []
        for i, snapped_pt in enumerate(tied_points):
            vertex_id = self.graph.findVertex(snapped_pt)
            # DEBUG
            # vertex_pt = self.graph.vertex(vertex_id).point()
            # snap_dist = snapped_pt.distance(QgsPointXY(pts_to_tie[i]))
            # self.log.emit("info",
            #               f"pt[{i}] '{self.points_list[i]['label']}': "
            #               f"envoyé=({pts_to_tie[i].x():.1f},{pts_to_tie[i].y():.1f}) "
            #               f"→ snappé=({snapped_pt.x():.1f},{snapped_pt.y():.1f}) "
            #               f"→ vertex {vertex_id} @ ({vertex_pt.x():.1f},{vertex_pt.y():.1f}) "
            #               f"snap_dist={snap_dist:.1f}m"
            #               )
            # # Arcs connectés à ce vertex
            # out_edges = self.graph.vertex(vertex_id).outgoingEdges()
            # in_edges = self.graph.vertex(vertex_id).incomingEdges()
            # self.log.emit("info",
            #               f"  → {len(out_edges)} arcs sortants, {len(in_edges)} arcs entrants"
            #               )

            self.vertex_map[i] = vertex_id
            if vertex_id < 0:
                snapped_ko.append(self.points_list[i].get("label", f"idx_{i}"))

        if snapped_ko:
            self.log.emit(
                "warning",
                f"{len(snapped_ko)} point(s) non snappé(s) au réseau : "
                f"{', '.join(snapped_ko[:5])}{'...' if len(snapped_ko) > 5 else ''}. "
                f"Essayez d'augmenter la tolérance (actuellement {self.tolerance} m)."
            )

        self.log.emit(
            "success",
            f"Graphe construit en {network_crs} : "
            f"{self.graph.vertexCount()} sommets, {self.graph.edgeCount()} arcs"
        )

    # ───── Générer la matrice au format attendu par or-tool ──────────────────────
    def generate(self) -> list[list[int]] | None:

        if not self.points_list:
            self.log.emit("error", "Aucun point transmis à GenerateMatrixQgis")
            return None

        n = len(self.points_list)
        self.log.emit("info", f"Construction du graphe réseau pour une matrice {n}×{n}...")

        try:
            self._build_graph()
        except Exception as e:
            self.log.emit("error", f"Erreur lors de la construction du graphe : {e}")
            return None

        matrix = []
        null_count = 0

        for i in range(n):
            self.progress.emit(int(i / n * 100))

            origin_vertex = self.vertex_map.get(i)
            if origin_vertex is None or origin_vertex < 0:
                self.log.emit(
                    "warning",
                    f"Point '{self.points_list[i].get('label', i)}' (index {i}) "
                    f"non connecté au réseau — ligne BIG."
                )
                row = [self.BIG if j != i else 0 for j in range(n)]
                matrix.append(row)
                null_count += n - 1
                continue

            # Dijkstra depuis origin_vertex — distances en mètres (CRS métrique)
            (_tree, costs) = QgsGraphAnalyzer.dijkstra(self.graph, origin_vertex, 0)

            row = []
            for j in range(n):
                if i == j:
                    row.append(0)
                    continue

                dest_vertex = self.vertex_map.get(j)
                if dest_vertex is None or dest_vertex < 0:
                    row.append(self.BIG)
                    null_count += 1
                    continue

                dist = costs[dest_vertex]
                if dist >= 0:
                    row.append(int(round(dist)))
                else:
                    row.append(self.BIG)
                    null_count += 1

            matrix.append(row)

        if null_count > 0:
            self.log.emit(
                "warning",
                f"{null_count} cellule(s) non atteignable(s) dans la matrice "
                f"(valeur sentinelle : {self.BIG} m)."
            )

        self.progress.emit(100)
        self.log.emit("success", f"Matrice Qgis {n}×{n} calculée avec succès")
        return matrix

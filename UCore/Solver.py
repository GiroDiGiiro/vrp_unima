"""
solver.py — Solver OR-Tools pour tournées optimisées
=====================================================
Rôle unique : lire des CSV, résoudre, exporter result.csv + status.json.


MODES :
    tsp-path    Chemin unique. Départ = point le plus éloigné de Home.
              Arrivée = Home.

    tsp-loop    Boucle unique. Départ = Arrivée = Home.

     vrp-dist    X boucles avec distance maximale par boucle (--max_km).
              OR-Tools détermine la répartition des points.

    vrp-loops  X boucles avec équilibrage du nombre de points (--loops).

    vrp-maxpoints X boucles avec un nombre maximum de points par boucle (--max_points).
                OR-Tools détermine la répartition optimale.

COMMUNICATION AVEC LE PLUGIN QGIS :
    stdout      Chaque ligne est préfixée :
                [INFO] ...         → log informatif
                [OK]   ...         → étape réussie
                [WARN] ...         → avertissement non bloquant
                [ERROR] ...        → erreur bloquante
    status.json Fichier JSON écrit dans output_dir à la fin de chaque
              exécution, succès ou erreur.
    returncode  0 = succès, 1 = erreur.

USAGE :
    python solver.py --mode tsp-path   --input pts.csv --matrix mat.csv --output_dir C:/res/
    python solver.py --mode tsp-loop   --input pts.csv --matrix mat.csv --output_dir C:/res/
    python solver.py --mode vrp-dist   --input pts.csv --matrix mat.csv --output_dir C:/res/  --max_km 150
    python solver.py --mode vrp-loops --input pts.csv --matrix mat.csv --output_dir C:/res/ --loops 10
    python solver.py --mode vrp-maxpoints --input pts.csv --matrix mat.csv --output_dir C:/res/ --max_points 15

SORTIES :
    result_<mode>.csv   Ordre de passage avec distances cumulées
    status.json         Statut final (succès ou erreur, métadonnées)
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import argparse
import csv
import json
import math
import os
import time
import traceback

from ortools.constraint_solver import pywrapcp
from ortools.constraint_solver import routing_enums_pb2


# ===========================================================================
# COMMUNICATION STDOUT → QGIS
# ===========================================================================

def log_info(msg: str):
    """Message informatif — affiché dans le log QGIS."""
    print(f"[INFO] {msg}", flush=True)


def log_ok(msg: str):
    """Étape réussie."""
    print(f"[OK]   {msg}", flush=True)


def log_warn(msg: str):
    """Avertissement non bloquant."""
    print(f"[WARN] {msg}", flush=True)


def log_error(msg: str):
    """Erreur bloquante — sera capturée par le plugin QGIS."""
    print(f"[ERROR] {msg}", flush=True)


# ===========================================================================
# STATUS.JSON
# ===========================================================================

def write_status(output_dir: str, success: bool, mode: str,
                 result_csv: str | None = None,
                 n_points: int = 0,
                 n_routes: int = 0,
                 total_km: float = 0.0,
                 routes_summary: list | None = None,
                 warnings: list | None = None,
                 error: str | None = None):
    """
    Écrit le fichier status.json dans output_dir.

    Contenu :
        success        : bool   — True si la résolution a abouti
        mode           : str    — mode utilisé
        n_points       : int    — nombre de points visités (hors Home)
        n_routes       : int    — nombre de boucles/routes générées
        total_km       : float  — distance totale en km
        routes_summary : list   — [{loop, n_points, km}, ...] par boucle
        result_csv     : str|null — chemin absolu vers le CSV résultat
        warnings       : list   — avertissements non bloquants
        error          : str|null — message d'erreur si success=False

    Le plugin QGIS lit ce fichier après la fin du subprocess pour
    décider quoi afficher (recharger la couche ou afficher l'erreur).
    """
    status = {
        "success": success,
        "mode": mode,
        "n_points": n_points,
        "n_routes": n_routes,
        "total_km": total_km,
        "routes_summary": routes_summary or [],
        "result_csv": result_csv,
        "warnings": warnings or [],
        "error": error,
    }
    path = os.path.join(output_dir, "status.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    return path


# ===========================================================================
# 1. LECTURE CSV POINTS
# ===========================================================================

def load_points(csv_path: str) -> list[dict]:
    """
    Charge les points depuis le CSV exporté par le plugin QGIS.
    Colonnes : id, label, x (lon WGS84), y (lat WGS84), demand.
    Home (demand=0) est forcé en position [0].
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Fichier points introuvable : {csv_path}")

    points = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            points.append({
                "id": int(row["id"]),
                "label": row["label"],
                "x": float(row["x"]),
                "y": float(row["y"]),
                "demand": int(row.get("demand", 1)),
            })

    if not points:
        raise ValueError(f"CSV vide : {csv_path}")

    # Vérification HOME
    n_home = sum(1 for p in points if p["demand"] == 0)
    if n_home == 0:
        raise ValueError("Aucun point Home (demand=0) trouvé dans le CSV.")
    if n_home > 1:
        raise ValueError(f"{n_home} points Home trouvés — un seul attendu.")
    if points[0]["demand"] != 0:
        raise ValueError(
            "Le point Home (demand=0) doit être en première ligne du CSV.\n"
            "Ajoutez pt_list.sort(key=lambda p: p['demand']) dans test.py avant l'export."
        )

    log_ok(f"{len(points)} points chargés "
           f"(Home='{points[0]['label']}', {len(points) - 1} à visiter)")
    return points


# ===========================================================================
# 2. LECTURE CSV MATRICE
# ===========================================================================

def load_matrix(matrix_path: str, n_points: int,
                warnings: list) -> list[list[int]]:
    """
    Charge la matrice de distances depuis un CSV carré n×n.
    Valeurs en mètres, converties en int pour OR-Tools.
    Les avertissements (diagonale non nulle, etc.) sont collectés
    dans la liste warnings pour inclusion dans status.json.
    """
    if not os.path.exists(matrix_path):
        raise FileNotFoundError(f"Fichier matrice introuvable : {matrix_path}")

    matrix = []
    with open(matrix_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        first_row = next(reader, None)
        if first_row is None:
            raise ValueError(f"Matrice vide : {matrix_path}")
        try:
            matrix.append([int(float(v)) for v in first_row])
        except ValueError:
            log_info("En-tête détecté dans la matrice, ignoré.")
        for row in reader:
            if row:
                matrix.append([int(float(v)) for v in row])

    n = len(matrix)
    if n != n_points:
        raise ValueError(
            f"La matrice a {n} lignes mais {n_points} points ont été chargés.\n"
            "L'ordre et le nombre de lignes doivent correspondre à points.csv."
        )
    for i, row in enumerate(matrix):
        if len(row) != n_points:
            raise ValueError(
                f"Ligne {i} de la matrice : {len(row)} colonnes "
                f"(attendu {n_points})."
            )
    for i in range(n):
        if matrix[i][i] != 0:
            msg = f"Diagonale [{i}][{i}]={matrix[i][i]} forcée à 0."
            log_warn(msg)
            warnings.append(msg)
            matrix[i][i] = 0

    log_ok(f"Matrice {n}×{n} chargée")
    return matrix


# ===========================================================================
# 3. HELPERS OR-TOOLS
# ===========================================================================

def _make_routing(n_points: int, n_vehicles: int, depot: int):
    manager = pywrapcp.RoutingIndexManager(n_points, n_vehicles, depot)
    routing = pywrapcp.RoutingModel(manager)
    return manager, routing


def _add_distance_callback(manager, routing, matrix: list[list[int]]) -> int:
    def distance_callback(from_index: int, to_index: int) -> int:
        return matrix[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    cb_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(cb_index)
    return cb_index


def _search_params(time_limit_s: int):
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC)
    params.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH)
    params.time_limit.seconds = time_limit_s
    return params


def _extract_route(manager, routing, solution, vehicle_id: int) -> list[int]:
    route = []
    index = routing.Start(vehicle_id)
    while not routing.IsEnd(index):
        route.append(manager.IndexToNode(index))
        index = solution.Value(routing.NextVar(index))
    route.append(manager.IndexToNode(index))
    return route


def _route_distance_km(route: list[int], matrix: list[list[int]]) -> float:
    total = sum(matrix[route[i]][route[i + 1]] for i in range(len(route) - 1))
    return round(total / 1000, 1)


def _build_routes_summary(routes: list[list[int]],
                          matrix: list[list[int]],
                          mode: str) -> tuple[list[dict], float]:
    """
    Construit le résumé par boucle pour status.json et les logs.
    Retourne (routes_summary, total_km).
    """
    summary = []
    total = 0.0
    for i, route in enumerate(routes):
        n_pts = len(route) - 1 if mode == "tsp-path" else len(route) - 2
        d = _route_distance_km(route, matrix)
        total += d
        summary.append({"loop": i + 1, "n_points": n_pts, "km": d})
        label = "Trajet" if len(routes) == 1 else f"Boucle {i + 1}"
        log_info(f"{label} : {n_pts} pts | {d} km")
    return summary, round(total, 1)


# ===========================================================================
# 4. MODE TSP-PATH
# ===========================================================================

def solve_tsp_path(points: list[dict],
                   matrix: list[list[int]],
                   time_limit_s: int) -> list[list[int]]:
    """
    Chemin unique. Départ = point le plus éloigné de Home. Arrivée = Home.
    """
    n = len(points)
    dists = [matrix[0][i] for i in range(n)]
    dists[0] = -1
    start_idx = dists.index(max(dists))
    log_info(f"Départ : '{points[start_idx]['label']}' "
             f"({matrix[0][start_idx] / 1000:.1f} km de Home)")

    manager = pywrapcp.RoutingIndexManager(n, 1, [start_idx], [0])
    routing = pywrapcp.RoutingModel(manager)
    _add_distance_callback(manager, routing, matrix)

    solution = routing.SolveWithParameters(_search_params(time_limit_s))
    if not solution:
        raise RuntimeError(
            "TSP-path : aucune solution trouvée.\n"
            "Augmentez --time_limit ou vérifiez la matrice."
        )
    return [_extract_route(manager, routing, solution, 0)]


# ===========================================================================
# 5. MODE TSP-LOOP
# ===========================================================================

def solve_tsp_loop(points: list[dict],
                   matrix: list[list[int]],
                   time_limit_s: int) -> list[list[int]]:
    """
    Boucle unique classique. Départ = Arrivée = Home.
    """
    n = len(points)
    manager, routing = _make_routing(n, 1, depot=0)
    _add_distance_callback(manager, routing, matrix)

    solution = routing.SolveWithParameters(_search_params(time_limit_s))
    if not solution:
        raise RuntimeError(
            "TSP-loop : aucune solution trouvée.\n"
            "Augmentez --time_limit ou vérifiez la matrice."
        )
    return [_extract_route(manager, routing, solution, 0)]


# ===========================================================================
# 6. MODE VRP-DIST
# ===========================================================================

def solve_vrp_dist(points: list[dict],
                   matrix: list[list[int]],
                   max_km: float,
                   time_limit_s: int) -> list[list[int]]:
    """
    VRP avec distance maximale par boucle.
    """
    n = len(points)
    max_m = int(max_km * 1000)

    # Vérification préalable de faisabilité
    impossible = [
        points[i]["label"]
        for i in range(1, n)
        if matrix[0][i] * 2 > max_m
    ]
    if impossible:
        min_needed = max(matrix[0][i] for i in range(1, n)) * 2 / 1000
        raise ValueError(
            f"--max_km {max_km} trop petit : {len(impossible)} point(s) "
            f"nécessitent un aller-retour > max_km.\n"
            f"Distance minimale requise : {min_needed:.1f} km.\n"
            f"Points concernés : {', '.join(impossible[:5])}"
            f"{'...' if len(impossible) > 5 else ''}"
        )

    # Nombre de véhicules = borne supérieure théorique (1 véhicule par point)
    # OR-Tools n'utilisera que ce qui est nécessaire
    n_vehicles = n - 1  # au pire, 1 point par boucle

    log_info(f"VRP-dist : max {max_km} km/boucle, ")

    manager, routing = _make_routing(n, n_vehicles, depot=0)
    cb_idx = _add_distance_callback(manager, routing, matrix)

    routing.AddDimension(cb_idx, 0, max_m, True, "Distance")

    solution = routing.SolveWithParameters(_search_params(time_limit_s))
    if not solution:
        raise RuntimeError(
            f"VRP-dist : aucune solution avec max_km={max_km} "
            f"et {n_vehicles} véhicules.\n"
            "Augmentez --max_km ou --time_limit."
        )

    routes = [
        _extract_route(manager, routing, solution, v)
        for v in range(n_vehicles)
        if len(_extract_route(manager, routing, solution, v)) > 2
    ]
    if not routes:
        raise RuntimeError("VRP-dist : toutes les boucles sont vides.")
    return routes


# ===========================================================================
# 7. MODE vrp-loops
# ===========================================================================

def solve_vrp_loops(points: list[dict],
                     matrix: list[list[int]],
                     n_vehicles: int,
                     time_limit_s: int) -> list[list[int]]:
    """
    VRP avec équilibrage du nombre de points par boucle.
    Capacité = ceil(n_pts / n_vehicles) par véhicule.
    """
    n = len(points)
    n_pts = n - 1
    capacity = math.ceil(n_pts / n_vehicles)
    log_info(f"vrp-loops : {capacity} points max/boucle")

    manager, routing = _make_routing(n, n_vehicles, depot=0)
    _add_distance_callback(manager, routing, matrix)

    demands = [p["demand"] for p in points]

    def demand_callback(from_index: int) -> int:
        return demands[manager.IndexToNode(from_index)]

    demand_cb = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb, 0, [capacity] * n_vehicles, True, "Capacity"
    )

    solution = routing.SolveWithParameters(_search_params(time_limit_s))
    if not solution:
        raise RuntimeError(
            "vrp-loops : aucune solution.\n"
            "Augmentez --loops ou --time_limit."
        )

    routes = [
        _extract_route(manager, routing, solution, v)
        for v in range(n_vehicles)
        if len(_extract_route(manager, routing, solution, v)) > 2
    ]
    if not routes:
        raise RuntimeError("vrp-loops : toutes les boucles sont vides.")
    return routes


# ===========================================================================
# 7b. MODE VRP-MAXPOINTS
# ===========================================================================

def solve_vrp_maxpoints(points: list[dict],
                        matrix: list[list[int]],
                        max_points_per_loop: int,
                        time_limit_s: int) -> list[list[int]]:
    """
    VRP avec un nombre MAXIMUM de points par boucle.
    Le nombre de véhicules est calculé automatiquement si --loops n'est pas
    fourni, sinon il est utilisé comme borne supérieure.
    Contrainte de capacité : chaque véhicule ne peut visiter plus de
    max_points_per_loop points (hors dépôt).
    """
    n = len(points)
    n_pts = n - 1
    n_vehicles = math.ceil(n_pts / max_points_per_loop)

    log_info(
        f"VRP-maxpoints : max {max_points_per_loop} pts/boucle, "
        f"Nombre de boucle : {n_vehicles} "
    )

    manager, routing = _make_routing(n, n_vehicles, depot=0)
    _add_distance_callback(manager, routing, matrix)

    demands = [p["demand"] for p in points]

    def demand_callback(from_index: int) -> int:
        return demands[manager.IndexToNode(from_index)]

    demand_cb = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb, 0, [max_points_per_loop] * n_vehicles, True, "Capacity"
    )

    solution = routing.SolveWithParameters(_search_params(time_limit_s))
    if not solution:
        raise RuntimeError(
            f"VRP-maxpoints : aucune solution avec max_points={max_points_per_loop} "
            f"et {n_vehicles} véhicules.\n"
            "Augmentez --loops ou --time_limit."
        )

    routes = [
        _extract_route(manager, routing, solution, v)
        for v in range(n_vehicles)
        if len(_extract_route(manager, routing, solution, v)) > 2
    ]
    if not routes:
        raise RuntimeError("VRP-maxpoints : toutes les boucles sont vides.")
    return routes


# ===========================================================================
# 8. EXPORT CSV RÉSULTAT
# ===========================================================================

def export_result_csv(routes: list[list[int]],
                      points: list[dict],
                      matrix: list[list[int]],
                      mode: str,
                      out_path: str) -> None:
    """
    Exporte le résultat dans un CSV rechargeable par le plugin QGIS.

    Colonnes :
        loop             : numéro de boucle (1-based)
        order            : rang dans la boucle (0 = départ)
        id               : id original du point (couche QGIS)
        label            : nom lisible
        x                : longitude WGS84
        y                : latitude WGS84
        dist_from_prev_m : distance depuis le point précédent (mètres)
        dist_from_prev_km: idem en kilomètres
    """
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["loop", "order", "id", "label", "x", "y",
                         "dist_from_prev_m"])
        for loop_idx, route in enumerate(routes):
            for order, node_idx in enumerate(route):
                pt = points[node_idx]
                dist_m = 0 if order == 0 else matrix[route[order - 1]][node_idx]
                writer.writerow([
                    loop_idx + 1, order,
                    pt["id"], pt["label"],
                    pt["x"], pt["y"],
                    dist_m
                ])


# ===========================================================================
# 9. MAIN
# ===========================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Solver OR-Tools — communication via stdout + status.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--mode", required=True,
                        choices=["tsp-path", "tsp-loop", "vrp-dist", "vrp-loops", "vrp-maxpoints"])

    parser.add_argument("--input", required=True,
                        help="Chemin vers points.csv")
    parser.add_argument("--matrix", required=True,
                        help="Chemin vers matrix.csv (n×n, mètres)")
    parser.add_argument("--output_dir", required=True,
                        help="Dossier de sortie")
    parser.add_argument("--loops", type=int, default=5,
                        help="Nb de boucles / véhicules max (VRP, défaut: 5)")
    parser.add_argument("--max_km", type=float, default=1000.0,
                        help="Distance max/boucle en km (vrp-dist, défaut: 100)")
    parser.add_argument("--time_limit", type=int, default=30,
                        help="Limite solver en secondes (défaut: 30)")
    parser.add_argument("--max_points", type=int, default=20,
                        help="Nb maximum de points par boucle (vrp-maxpoints, défaut: 20)")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    mode = args.mode
    warnings = []  # collecte des avertissements pour status.json

    # En-tête de log
    log_info(f"Mode={mode.upper()} | "
             f"loops={args.loops} | "
             f"max_km={args.max_km} | "
             f"time_limit={args.time_limit}s")

    # Bloc try global : toute exception non gérée produit un status.json d'erreur
    try:

        # --- Chargement points ---
        log_info("Chargement des points...")
        points = load_points(args.input)

        # --- Chargement matrice ---
        log_info("Chargement de la matrice...")
        matrix = load_matrix(args.matrix, len(points), warnings)

        # --- Résolution ---
        log_info("Résolution en cours...")
        t0 = time.time()

        if mode == "tsp-path":
            routes = solve_tsp_path(points, matrix, args.time_limit)
        elif mode == "tsp-loop":
            routes = solve_tsp_loop(points, matrix, args.time_limit)
        elif mode == "vrp-dist":
            routes = solve_vrp_dist(points, matrix, args.max_km, args.time_limit)
        elif mode == "vrp-loops":
            routes = solve_vrp_loops(points, matrix, args.loops, args.time_limit)
        elif mode == "vrp-maxpoints":
            routes = solve_vrp_maxpoints(points, matrix, args.max_points, args.time_limit)
        else:
            raise ValueError(f'Mode {mode} not recognized\nMode choices : tsp-path, tsp-loop, vrp-dist, vrp-loops')

        elapsed = round(time.time() - t0, 1)

        # --- Résumé ---
        routes_summary, total_km = _build_routes_summary(routes, matrix, mode)
        log_info(f"Total : {total_km} km | Calcul : {elapsed}s")

        # --- Export CSV ---
        base = os.path.join(args.output_dir, f"result_{mode}")
        result_csv = base + ".csv"
        export_result_csv(routes, points, matrix, mode, result_csv)

        # --- Status JSON succès ---
        status_path = write_status(
            output_dir=args.output_dir,
            success=True,
            mode=mode,
            result_csv=os.path.abspath(result_csv),
            n_points=len(points) - 1,
            n_routes=len(routes),
            total_km=total_km,
            routes_summary=routes_summary,
            warnings=warnings,
            error=None,
        )
        sys.exit(0)

    except (FileNotFoundError, ValueError) as e:
        # Erreur de données : message clair pour l'utilisateur
        msg = str(e)
        log_error(msg)
        write_status(args.output_dir, False, mode, error=msg, warnings=warnings)
        sys.exit(1)

    except RuntimeError as e:
        # Erreur solver OR-Tools : pas de solution trouvée
        msg = str(e)
        log_error(msg)
        write_status(args.output_dir, False, mode, error=msg, warnings=warnings)
        sys.exit(1)

    except Exception as e:
        # Erreur inattendue : on inclut la stack trace complète dans le JSON
        msg = f"Erreur inattendue : {type(e).__name__}: {e}"
        tb = traceback.format_exc()
        log_error(msg)
        log_error(tb)
        write_status(args.output_dir, False, mode,
                     error=f"{msg}\n\n{tb}", warnings=warnings)
        sys.exit(1)


if __name__ == "__main__":
    main()

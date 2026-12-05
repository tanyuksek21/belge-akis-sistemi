"""Akış şeması: yerleşim hesabı (saf Python) ve şablon için veri hazırlığı.

Birimler başlangıç biriminden itibaren BFS katmanlarına, soldan sağa yerleştirilir. Aynı katmandakiler
alt alta durur. Başlangıçtan ulaşılamayanlar en sağdaki ek katmana konur. Oklar üç biçimde çizilir:
ileri (BFS gereği hep bitişik katmana), aynı katman (sağ kenarda dışa taşan eğri) ve geri dönüş (altta
kavis). Kavisler ayrı "şeritlerde" çizilir, böylece üst üste binmezler.
Koordinatlar yalnızca girdiye bağlıdır (deterministik).
"""

from collections import defaultdict, deque

from .models import unit_sort_key

SIZES = {
    False: {"w": 160, "h": 50, "gx": 100, "gy": 28, "pad": 16, "lane": 16, "bulge": 26, "chars": 21},
    True: {"w": 108, "h": 32, "gx": 46, "gy": 14, "pad": 10, "lane": 10, "bulge": 14, "chars": 14},
}


def _round(value):
    return round(value, 1)


def _truncate(text, limit):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def compute_layout(node_ids, edges, start_id, compact=False):
    """Düğüm ve ok koordinatlarını hesaplar.

    node_ids: düğüm kimlikleri (görünüm sırası korunur); edges: (kaynak, hedef) çiftleri; start_id: başlangıç.
    Döndürür: {"nodes": {id: {x, y, w, h, layer, unreachable}}, "edges": [{from, to, kind, path, ...}],
    "width": w, "height": h}.
    """
    size = SIZES[bool(compact)]
    w, h, gx, gy, pad, lane_step = (size[key] for key in ("w", "h", "gx", "gy", "pad", "lane"))

    nodes = list(dict.fromkeys(node_ids))
    if start_id not in nodes:
        nodes.insert(0, start_id)
    order = {node: index for index, node in enumerate(nodes)}
    edge_list = []
    for source, target in edges:
        if source != target and source in order and target in order and (source, target) not in edge_list:
            edge_list.append((source, target))
    edge_list.sort(key=lambda pair: (order[pair[0]], order[pair[1]]))

    outgoing = defaultdict(list)
    for source, target in edge_list:
        outgoing[source].append(target)

    layer_of = {start_id: 0}
    queue = deque([start_id])
    while queue:
        node = queue.popleft()
        for target in outgoing[node]:
            if target not in layer_of:
                layer_of[target] = layer_of[node] + 1
                queue.append(target)
    unreachable = {node for node in nodes if node not in layer_of}
    if unreachable:
        extra = max(layer_of.values()) + 1
        for node in nodes:
            if node in unreachable:
                layer_of[node] = extra

    layers = [[] for _ in range(max(layer_of.values()) + 1)]
    for node in nodes:
        layers[layer_of[node]].append(node)
    # Kesişimi azaltmak için her katmanı, bir önceki katmandaki öncüllerinin ortalama sırasına göre diz.
    for index in range(1, len(layers)):
        previous = {node: pos for pos, node in enumerate(layers[index - 1])}

        def key(node, previous=previous):
            positions = [previous[s] for s, t in edge_list if t == node and s in previous]
            return (sum(positions) / len(positions) if positions else float("inf"), order[node])

        layers[index].sort(key=key)

    # Ok sınıflandırması.
    classified = []
    for source, target in edge_list:
        delta = layer_of[target] - layer_of[source]
        # BFS katmanlarında ileri geçiş her zaman tam bir katman ilerler (delta == 1).
        kind = "forward" if delta == 1 else "same" if delta == 0 else "back"
        classified.append({"from": source, "to": target, "kind": kind})
    pairs = set(edge_list)
    for edge in classified:
        edge["bidirectional"] = (edge["to"], edge["from"]) in pairs

    arcs_bottom = [e for e in classified if e["kind"] == "back"]

    def span(edge):
        return (abs(layer_of[edge["to"]] - layer_of[edge["from"]]), order[edge["from"]], order[edge["to"]])

    for lane, edge in enumerate(sorted(arcs_bottom, key=span)):
        edge["lane"] = lane
    for lane, edge in enumerate(e for e in classified if e["kind"] == "same"):
        edge["lane"] = lane

    top_margin = pad
    bottom_margin = pad + (len(arcs_bottom) + 1) * lane_step if arcs_bottom else pad

    tallest = max(len(layer) for layer in layers)
    column_height = tallest * h + (tallest - 1) * gy
    coords = {}
    for index, layer in enumerate(layers):
        used = len(layer) * h + (len(layer) - 1) * gy
        top = top_margin + (column_height - used) / 2
        for position, node in enumerate(layer):
            coords[node] = {
                "x": _round(pad + index * (w + gx)),
                "y": _round(top + position * (h + gy)),
                "w": w,
                "h": h,
                "layer": index,
                "unreachable": node in unreachable,
            }
    content_right = pad + len(layers) * w + (len(layers) - 1) * gx
    # Same-layer kavisleri son katmanın sağına taşabilir.
    same_edges = [e for e in classified if e["kind"] == "same"]
    right_extra = 0
    if same_edges and any(layer_of[e["from"]] == len(layers) - 1 for e in same_edges):
        right_extra = size["bulge"] + lane_step * (max(e["lane"] for e in same_edges) + 1)
    width = content_right + pad + right_extra
    content_bottom = top_margin + column_height
    height = content_bottom + bottom_margin

    # Kenar portları: aynı kenarı paylaşan oklar kenar boyunca eşit aralıkla dağıtılır.
    ports = defaultdict(list)  # (düğüm, kenar) -> [(sıralama anahtarı, ok sırası, uç)]
    for number, edge in enumerate(classified):
        a, b = edge["from"], edge["to"]
        if edge["kind"] == "forward":
            ports[(a, "right")].append((coords[b]["y"], number, "s"))
            ports[(b, "left")].append((coords[a]["y"], number, "t"))
        elif edge["kind"] == "same":
            ports[(a, "right")].append((coords[b]["y"], number, "s"))
            ports[(b, "right")].append((coords[a]["y"], number, "t"))
        else:
            ports[(a, "bottom")].append((coords[b]["x"], number, "s"))
            ports[(b, "bottom")].append((coords[a]["x"], number, "t"))
    point = {}
    for (node, side), items in ports.items():
        items.sort()
        box = coords[node]
        for index, (_, number, end) in enumerate(items):
            fraction = (index + 1) / (len(items) + 1)
            if side == "right":
                point[(number, end)] = (box["x"] + w, box["y"] + h * fraction)
            elif side == "left":
                point[(number, end)] = (box["x"], box["y"] + h * fraction)
            else:
                point[(number, end)] = (box["x"] + w * fraction, box["y"] + h)

    result_edges = []
    for number, edge in enumerate(classified):
        (x1, y1), (x2, y2) = point[(number, "s")], point[(number, "t")]
        kind = edge["kind"]
        if kind == "forward":
            dx = (x2 - x1) / 2
            path = f"M{_round(x1)},{_round(y1)} C{_round(x1 + dx)},{_round(y1)} {_round(x2 - dx)},{_round(y2)} {_round(x2)},{_round(y2)}"
        elif kind == "same":
            bulge = size["bulge"] + lane_step * edge["lane"]
            path = f"M{_round(x1)},{_round(y1)} C{_round(x1 + bulge)},{_round(y1)} {_round(x2 + bulge)},{_round(y2)} {_round(x2)},{_round(y2)}"
        else:
            # Kübik eğrinin tepe noktası t=0.5'te (y0 + 3Y + 3Y + y1) / 8; istenen derinliğe göre Y bulunur.
            extreme = content_bottom + lane_step * (edge["lane"] + 1)
            control = (extreme * 8 - y1 - y2) / 6
            path = f"M{_round(x1)},{_round(y1)} C{_round(x1)},{_round(control)} {_round(x2)},{_round(control)} {_round(x2)},{_round(y2)}"
        result_edges.append({**edge, "path": path})

    return {
        "nodes": coords,
        "edges": result_edges,
        "width": _round(width),
        "height": _round(height),
        "layers": [list(layer) for layer in layers],
    }


def build_flow_diagram(flow, current_unit_id=None, compact=False, prefix="fd"):
    """Akışın kayıtlı geçişlerinden şablonun çizeceği veriyi üretir (sabit sayıda sorgu)."""
    units = {unit.pk: unit for unit in flow.units.all()}
    start = flow.start_unit
    units.setdefault(start.pk, start)
    transitions = list(flow.transitions.values_list("from_unit_id", "to_unit_id"))
    missing = {pk for pair in transitions for pk in pair} - set(units)
    if missing:
        units.update({unit.pk: unit for unit in flow.units.model.objects.filter(pk__in=missing)})
    ordered = [unit.pk for unit in sorted(units.values(), key=unit_sort_key)]
    layout = compute_layout(ordered, transitions, start.pk, compact=compact)

    unreachable = {pk for pk, box in layout["nodes"].items() if box["unreachable"]}
    no_return = set(flow.units_without_return_path().values_list("pk", flat=True))
    limit = SIZES[bool(compact)]["chars"]

    nodes = []
    for pk in ordered:
        unit = units[pk]
        box = layout["nodes"][pk]
        tags = []
        css = ["fd-node"]
        if pk == start.pk:
            css.append("fd-start")
            tags.append("Başlangıç")
        if pk in unreachable:
            css.append("fd-unreachable")
            tags.append("Ulaşılamıyor")
        if pk in no_return:
            css.append("fd-noreturn")
            tags.append("Dönüş yok")
        if not unit.is_active:
            css.append("fd-inactive")
            tags.append("Pasif")
        if pk == current_unit_id:
            css.append("fd-current")
            tags.insert(0, "Şu an burada")
        full = str(unit)
        label = _truncate(full, limit)
        tag_line = _truncate(" · ".join(tags), limit + 4) if tags else ""
        show_tag = bool(tag_line) and not compact
        nodes.append(
            {
                "pk": pk,
                "label": label,
                "full": full,
                "title": full + (f" ({', '.join(tags)})" if tags else ""),
                "tag": tag_line if show_tag else "",
                "css": " ".join(css),
                "x": box["x"],
                "y": box["y"],
                "w": box["w"],
                "h": box["h"],
                "cx": _round(box["x"] + box["w"] / 2),
                "name_y": _round(box["y"] + (box["h"] * 0.42 if show_tag else box["h"] / 2 + 4.5)),
                "tag_y": _round(box["y"] + box["h"] - 10),
            }
        )

    edges = []
    for edge in layout["edges"]:
        back = edge["kind"] == "back"
        edges.append(
            {
                "path": edge["path"],
                "css": "fd-edge fd-edge-back" if back else "fd-edge",
                "marker": f"{prefix}-arrow-back" if back else f"{prefix}-arrow",
                "title": f"{units[edge['from']]} → {units[edge['to']]}" + (" (geri dönüş)" if back else ""),
            }
        )

    by_source = defaultdict(list)
    for source, target in transitions:
        by_source[source].append(target)
    parts = [
        f"{units[source]} → " + ", ".join(str(units[t]) for t in sorted(by_source[source], key=lambda t: unit_sort_key(units[t])))
        for source in sorted(by_source, key=lambda s: unit_sort_key(units[s]))
    ]
    description = f"Başlangıç birimi: {start}. " + ("Geçişler: " + "; ".join(parts) + "." if parts else "Henüz geçiş tanımlanmadı.")
    if current_unit_id in units:
        description += f" Belge şu an {units[current_unit_id]} biriminde."

    return {
        "prefix": prefix,
        "compact": bool(compact),
        "width": layout["width"],
        "height": layout["height"],
        "nodes": nodes,
        "edges": edges,
        "has_back": any(edge["kind"] == "back" for edge in layout["edges"]),
        "has_unreachable": bool(unreachable),
        "has_no_return": bool(no_return),
        "has_current": current_unit_id in units,
        "label": f"Akış şeması: {flow.name}",
        "description": description,
    }

"""Live supplier prices, purchase orders and goods-in. Aerora writes the order document; a person sends it."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation

from . import documents, issues
from .store import RuleError, Store, now

GOOD_LIFE = ("active", "new product", "new at mouser", "")
NOTICE = "Aerora Dynamics. Confirm prices and terms with the supplier before you order."


def rates(store: Store) -> dict:
    cfg = json.loads((store.workspace / "config" / "purchasing.json").read_text(encoding="utf-8"))
    old = None
    if any(v and k != "INR" for k, v in cfg["rates_to_inr"].items()):
        day = cfg.get("rates_date")
        age = (dt.date.today() - dt.date.fromisoformat(day)).days if day else None
        old = "The exchange rates have no date" if age is None else f"The exchange rates are {age} days old" if age > cfg["max_rate_age_days"] else None
    return cfg | {"warning": old}


def _number(value):
    try:
        n = Decimal(str(value).replace(",", "").replace("₹", "").replace("$", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return float(n) if n.is_finite() and n >= 0 else None


def offer(raw: dict, cfg: dict) -> dict:
    """One distributor offer in our own words, with the price in rupees if the rate is known."""
    price, currency = _number(raw.get("unit_price")), (raw.get("currency") or "").upper()
    rate = cfg["rates_to_inr"].get(currency)
    return {"distributor": str(raw.get("distributor", ""))[:40], "sku": str(raw.get("distributor_part_number") or "")[:80], "mpn": str((raw.get("identity") or {}).get("manufacturer_part_number") or "")[:80],
            "unit_price": price, "currency": currency, "unit_cost_inr": round(price * rate * cfg["landed_cost_factor"], 2) if price is not None and rate else None,
            "stock": _number(raw.get("quantity_available")) if raw.get("quantity_available") is not None else None, "minimum": _number(raw.get("minimum_order_quantity") or 1), "buy": _number(raw.get("purchasable_quantity") or 0),
            "lead_time": str(raw.get("lead_time") or "")[:40], "lifecycle": str(raw.get("lifecycle") or "")[:60], "url": str(raw.get("product_url") or "")[:400], "at": now()}


def _key(mpn) -> str:
    """Distributors differ in case, spaces and hyphens."""
    return "".join(c for c in str(mpn).lower() if c.isalnum())


def _same_maker(ours, theirs) -> bool:
    a, b = (str(x or "").lower().replace(",", " ").split() for x in (ours, theirs))
    return not a or bool(b) and (a[0].startswith(b[0]) or b[0].startswith(a[0]))


def mouser_offer(raw: dict, need: int, cfg: dict) -> dict:
    """Mouser's own search prices one piece, so the price for our quantity is read from its price steps."""
    part = raw.get("raw") or {}
    least, step = int(_number(part.get("Min")) or 1), int(_number(part.get("Mult")) or 1)
    buy = max(least, -(-need // step) * step)
    steps = [(q, p) for b in part.get("PriceBreaks") or [] if (q := _number(b.get("Quantity"))) and (p := _number(b.get("Price"))) is not None and q <= buy]
    return offer(raw | {"purchasable_quantity": buy} | ({"unit_price": max(steps)[1]} if steps else {}), cfg)


def best(offers: list[dict], need: float) -> dict | None:
    """The cheapest offer that has enough stock, else the cheapest one. The order quantity counts, not only the unit price."""
    priced = [o for o in offers if o["unit_cost_inr"] is not None]
    cost = lambda o: o["unit_cost_inr"] * max(o["buy"] or 0, need)  # noqa: E731
    enough = [o for o in priced if (o["stock"] or 0) >= max(need, o["minimum"] or 1)]
    return min(enough or priced, key=cost, default=None) or (offers[0] if offers else None)


class Purchasing:
    def __init__(self, store: Store, hub):
        self.store, self.hub = store, hub

    # ---- live prices ---------------------------------------------------------
    async def update_prices(self, run_id, a) -> dict:
        cfg, sets = rates(self.store), max(1, int(a.get("aircraft") or 1))
        parts = [p for p in self.store.items("part") if p["status"] != "obsolete" and (not a.get("assembly") or p["data"].get("assembly") == a["assembly"])]
        rows, skipped, only_mouser = [], [], a.get("source") == "mouser"
        for p in parts:
            (rows if p["data"].get("mpn") and (only_mouser or p["data"].get("manufacturer")) else skipped).append(p)
        if not rows:
            raise RuleError("No part here has " + ("a part number" if only_mouser else "both a manufacturer and a part number") + ", so none can be looked up")
        actor, found, problems, unpriced = f"workflow:run-{run_id}", {}, {}, []
        quantity = lambda p: max(1, int((p["data"].get("quantity") or 1) * sets))  # noqa: E731
        want = {}
        for p in rows:  # the supplier service takes each part only once in a request
            want.setdefault(_key(p["data"]["mpn"]), []).append(p)
        keys = list(want)
        for i in range(0, len(keys), 10):
            batch = keys[i:i + 10]
            self.hub.progress(run_id, f"Looking up parts {i + 1} to {i + len(batch)} of {len(keys)}")
            items = [{"manufacturer": want[k][0]["data"]["manufacturer"], "manufacturer_part_number": want[k][0]["data"]["mpn"], "quantity": sum(quantity(p) for p in want[k])} for k in batch]
            if only_mouser:
                answer = await self.hub.child(run_id, "suppliers", "search_mouser_products", {"request": {"query": "|".join(want[k][0]["data"]["mpn"].strip() for k in batch), "mode": "part_number"}})
                if not isinstance(answer, dict) or not isinstance(answer.get("normalized_offers"), list):
                    raise RuleError("Mouser answered in a form that Aerora does not know")
                for raw in answer["normalized_offers"]:
                    who = raw.get("identity") or {}
                    group = want.get(k := _key(who.get("manufacturer_part_number") or ""))
                    if group and _same_maker(group[0]["data"].get("manufacturer"), who.get("manufacturer")):
                        found.setdefault(k, []).append(mouser_offer(raw, sum(quantity(p) for p in group), cfg))
                continue
            answer = await self.hub.child(run_id, "suppliers", "compare_component_offers", {"request": {"items": items}})
            sources = answer.get("sources") if isinstance(answer, dict) else None
            if not isinstance(sources, dict):
                raise RuleError("The supplier service answered in a form that Aerora does not know")
            for name, s in sources.items():
                if (s or {}).get("error"):
                    problems[name] = str(s["error"])[:300]
                for raw in (s or {}).get("results") or []:
                    o = offer(raw, cfg)
                    found.setdefault(_key(o["mpn"]), []).append(o)
        updated, missing, life = 0, [], {}
        for mpn, group in want.items():
            need = sum(quantity(p) for p in group)
            choice = best(found.get(mpn, []), need)
            if not choice:
                missing += [p["ref"] for p in group]
                continue
            if choice["unit_cost_inr"] is None:
                unpriced += [p["ref"] for p in group]
            for p in group:
                self.store.record(actor, p["ref"], offer=choice | {"others": len(found[mpn]) - 1})
                if p["status"] == "candidate" and choice["unit_cost_inr"] is not None:
                    self.store.update(actor, p["ref"], data={"unit_cost_inr": choice["unit_cost_inr"], "supplier": choice["distributor"]})
                updated += 1
                if choice["lifecycle"].lower() not in GOOD_LIFE:
                    life[p["ref"]] = (f"{p['data']['mpn']} is {choice['lifecycle'].lower()}", "high", f"{choice['distributor']} lists {p['ref']} as {choice['lifecycle']}")
        made = issues.sync(self.store, "system:suppliers", f"lifecycle:{a.get('assembly') or 'all'}", "purchasing", life, None, "Live supplier data") if not problems else {}
        return {"updated": updated, "not_found": missing, "no_rupee_price": unpriced, "without_part_number": [p["ref"] for p in skipped], "supplier_errors": problems, "rate_warning": cfg["warning"], "issues": made,
                "note": "Approved parts keep their approved cost. The live offer is shown next to it."}

    def register(self, wf):
        wf.add("update_live_prices", "write", "Look up price, stock and lifecycle of the parts list at the connected distributors. Part numbers and quantities are sent to them.",
               {"source": {"enum": ["digikey and mouser", "mouser"]}, "assembly": {"type": "string"}, "aircraft": {"type": "integer", "minimum": 1, "maximum": 10000}}, self.update_prices)

    # ---- orders ----------------------------------------------------------------
    def shortages(self, aircraft: int = 1) -> list[dict]:
        out = []
        on_order = {}
        for po in self.store.items("purchase_order"):
            if po["status"] in ("approved", "ordered", "part_received"):
                for x in po["data"].get("lines") or []:
                    on_order[x["part"]] = on_order.get(x["part"], 0) + x["quantity"] - x["received"]
        for p in self.store.items("part"):
            d = p["data"]
            if p["status"] == "obsolete" or not d.get("quantity"):
                continue
            need, have, coming = d["quantity"] * aircraft, d.get("on_hand", d.get("stock")) or 0, on_order.get(p["ref"], 0)
            if need > have + coming:
                out.append({"ref": p["ref"], "title": p["title"], "status": p["status"], "supplier": d.get("supplier", ""), "need": need, "have": have, "on_order": coming, "buy": need - have - coming,
                            "unit_cost_inr": d.get("unit_cost_inr"), "offer": d.get("offer")})
        return out

    def _lines(self, lines) -> list[dict]:
        out, seen = [], set()
        for x in lines:
            part = self.store.get(str(x["part"]).strip().upper())
            n, cost = _number(x["quantity"]), _number(x["unit_cost_inr"]) if x.get("unit_cost_inr") not in (None, "") else part["data"].get("unit_cost_inr")
            if part["kind"] != "part" or part["status"] == "obsolete":
                raise RuleError(f"{part['ref']} is not a part that can be ordered")
            if not n or n != int(n):
                raise RuleError(f"{part['ref']} needs a whole quantity of 1 or more")
            if part["ref"] in seen:
                raise RuleError(f"{part['ref']} is listed twice")
            seen.add(part["ref"])
            out.append({"part": part["ref"], "mpn": part["data"].get("mpn", ""), "title": part["title"], "quantity": int(n), "unit_cost_inr": cost, "received": 0})
        if not out:
            raise RuleError("An order needs at least one line")
        return out

    def order(self, actor, supplier, lines, expected="", delivery_to="") -> dict:
        s = self.store.get(str(supplier).strip().upper())
        if s["kind"] != "supplier" or s["status"] == "blocked":
            raise RuleError(f"{s['ref']} is not a supplier that can be used")
        rows = self._lines(lines)
        with self.store.tx():
            po = self.store.create(actor, "purchase_order", f"Order to {s['title']}", data={"supplier": s["ref"], "expected": expected, "delivery_to": delivery_to}, links=[s["ref"], *(x["part"] for x in rows)],
                                   system={"lines": rows, "total_inr": self._total(rows)})
        return po

    @staticmethod
    def _total(rows):
        return round(sum(x["quantity"] * (x["unit_cost_inr"] or 0) for x in rows), 2)

    def set_lines(self, actor, ref, lines) -> dict:
        po = self.store.get(ref)
        if po["kind"] != "purchase_order" or po["status"] != "draft":
            raise RuleError("Only a draft order can change")
        rows = self._lines(lines)
        return self.store.record(actor, ref, lines=rows, total_inr=self._total(rows))

    def receive(self, actor, ref, received: dict, lot="") -> dict:
        """Book goods in. Each line gets an incoming inspection, and only pieces that pass it count as stock."""
        with self.store.tx():
            po = self.store.get(ref)
            if po["kind"] != "purchase_order" or po["status"] not in ("ordered", "part_received"):
                raise RuleError(f"{ref} has not been ordered")
            lines, made = [dict(x) for x in po["data"]["lines"]], []
            asked = {k.upper(): _number(v) for k, v in received.items() if v not in (None, "", 0, "0")}
            if unknown := asked.keys() - {x["part"] for x in lines}:
                raise RuleError(f"Not on this order: {', '.join(sorted(unknown))}")
            for x in lines:
                n = asked.get(x["part"], 0)
                if n is None or n != int(n):
                    raise RuleError(f"{x['part']} needs a whole quantity")
                if n > x["quantity"] - x["received"]:
                    raise RuleError(f"{x['part']}: {int(n)} arrived, but only {x['quantity'] - x['received']} are still open. Correct the count, or make a new order for the rest")
                if n:
                    x["received"] += int(n)
                    made.append(self.store.create(actor, "inspection", f"Incoming: {x['title']}", data={"type": "incoming", "part": x["part"], "quantity": n, "lot": lot}, links=[ref, x["part"]], system={"order": ref})["ref"])
            if not made:
                raise RuleError("Enter the quantity that arrived")
            self.store.record(actor, ref, lines=lines)
            self.store.set_status(actor, ref, "received" if all(x["received"] >= x["quantity"] for x in lines) else "part_received")
        return {"order": self.store.get(ref), "inspections": made}

    def close_short(self, actor, ref) -> dict:
        """Accept that the rest will not come."""
        with self.store.tx():
            po = self.store.get(ref)
            if po["kind"] != "purchase_order" or po["status"] != "part_received":
                raise RuleError(f"{ref} is not partly received")
            lines = [x | {"quantity": x["received"]} for x in po["data"]["lines"] if x["received"]]
            self.store.record(actor, ref, lines=lines, total_inr=self._total(lines))
            return self.store.set_status(actor, ref, "received", "Closed short")

    def take(self, actor, ref, change, reason) -> dict:
        """Move stock by hand: used in a build, lost, or corrected after a count."""
        with self.store.tx():
            part, n = self.store.get(ref), float(change)
            have = (part["data"].get("on_hand", part["data"].get("stock")) or 0) if part["kind"] == "part" else None
            if have is None or not n or n != int(n) or not str(reason or "").strip():
                raise RuleError("Give a part, a whole number that is not 0, and a reason")
            if have + n < 0:
                raise RuleError(f"{ref} has only {have:g} in stock")
            self.store.log(actor, "stock", ref, {"change": n, "reason": str(reason).strip()})
            return self.store.record(actor, ref, on_hand=have + n)

    def document(self, actor, ref) -> dict:
        po = self.store.get(ref)
        if po["kind"] != "purchase_order":
            raise RuleError(f"{ref} is not a purchase order")
        d, s = po["data"], self.store.get(po["data"]["supplier"])
        rows = [(i, x["part"], x["mpn"], x["title"], x["quantity"], "" if x["unit_cost_inr"] is None else f"{x['unit_cost_inr']:,.2f}", "" if x["unit_cost_inr"] is None else f"{x['quantity'] * x['unit_cost_inr']:,.2f}") for i, x in enumerate(d["lines"], 1)]
        draft = po["status"] in ("draft", "cancelled")
        paths = documents.write(self.store.workspace / "reports" / "orders" / ref, f"{ref}-rev{po['rev']}", f"Purchase order {ref}", f"{po['status'].upper()}, NOT A VALID ORDER" if draft else NOTICE,
                                [("Supplier", s["title"]), ("Supplier contact", s["data"].get("contact", "")), ("Supplier reference", d.get("supplier_reference", "")), ("Expected", d.get("expected", "")), ("Deliver to", d.get("delivery_to", "")), ("Status", po["status"])],
                                [("table", ["Line", "Our ID", "Part number", "Description", "Quantity", "Unit price (INR)", "Total (INR)"], rows), ("p", f"Total before tax: INR {d['total_inr']:,.2f}"), ("p", po["body"])])
        return {"files": [p.relative_to(self.store.workspace).as_posix() for p in paths]}

    def overview(self, aircraft: int = 1) -> dict:
        orders = self.store.items("purchase_order")
        today = f"{dt.date.today()}"
        return {"rates": rates(self.store), "shortages": self.shortages(aircraft), "suppliers": self.store.items("supplier"),
                "orders": [o | {"late": o["status"] in ("ordered", "part_received") and bool(o["data"].get("expected")) and o["data"]["expected"] < today} for o in orders]}

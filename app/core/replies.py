"""Replies grounded in current device telemetry or confirmed bus outcomes."""

import json
import re
import unicodedata

from app.schemas.simulation import SimulationContext, SimulationDevice


def _words(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in plain if not unicodedata.combining(c))))


# Information requests use a read-only path. Polite commands such as
# "peux-tu allumer la lampe ?" still go through the normal planner and Guard.
_INFO = re.compile(
    r"^(?:(?:bonjour|salut|jabfy) )*(?:(?:peux tu |pourrais tu |tu peux )?"
    r"(?:me dire |me montrer |me lister |m indiquer )|dis moi |indique moi |liste |"
    r"montre moi |(?:can|could) you (?:tell|show) me |je (?:veux|voudrais) savoir |tell me |show me |list |"
    r"quel(?:le)?s?\b|combien\b|y a t il\b|est ce que\b|"
    r"qu est ce qui\b|which\b|what\b|how many\b)"
)


# Common spoken forms include "fait moi" and "peux-tu me faire un bilan".
_REPORT = re.compile(
    r"^(?:(?:bonjour|salut|jabfy) )*(?:(?:peux tu |pourrais tu |tu peux )?(?:me )?"
    r"(?:fais|fait|faire|donne|donner|dresse|dresser|prepare|preparer)(?: moi)? "
    r"(?:un |le )?|(?:un |le )?)(?:rapport|bilan|point)\b"
)


def smoke_report(target: str, context: SimulationContext) -> str | None:
    subject = re.fullmatch(
        r" (?:(?:sur |concernant )?(?:le |la |les |du |des |mon |mes )?)"
        r"(?:detecteurs?|capteurs?) (?:de |a )?fumee?s?(?: (.*))?", target
    )
    if not subject:
        return None
    location = re.sub(r"^(?:(?:situe|dans|de|du|la|le|au) )+", "", subject[1] or "")
    room_ids = {room.id for room in context.home.rooms
                if location in {_words(room.id), _words(room.name)}}
    if location and not room_ids:
        return None  # Qualified or historical question: use the read-only answer path.
    devices = [d for d in context.devices if d.type == "smoke_sensor"
               and (not location or d.room_id in room_ids)]
    if not devices:
        return "Aucun détecteur de fumée dans " + (f"la pièce « {location} »." if location else "la maison.")
    reports = []
    for device in devices:
        smoke = device.state.get("smoke")
        reading = "état de détection inconnu"
        if smoke is True:
            reading = "fumée détectée"
        elif smoke is False:
            reading = "aucune fumée détectée"
        battery = device.state.get("battery")
        power = f"batterie à {battery} %" if type(battery) in (int, float) and 0 <= battery <= 100 else "niveau de batterie inconnu"
        reports.append(f"{device.name} ({device.room_name}) : {reading}, {power}.")
    return " ".join(reports)


def information_request(prompt: str) -> bool:
    words = _words(prompt)
    words = re.sub(r"^est ce que (?:tu peux|tu pourrais|vous pouvez) ", "", words)
    if _REPORT.match(words) or _INFO.match(words) or re.search(r"\b(?:est elle|est il|sont elles|sont ils)\b", words):
        return True
    return prompt.rstrip().endswith("?") and bool(re.search(r"\b(?:est|sont|is|are)\b", words))


def inventory_reply(prompt: str, context: SimulationContext) -> str | None:
    """Answer common unscoped French status queries without model inference.

    Leave qualified queries (room, device, conditions) to the read-only model.
    """
    words = _words(prompt)
    report = _REPORT.match(words)
    if report:
        return smoke_report(words[report.end():], context)
    match = re.search(
        r"\b(lampes?|lumieres?|eclairages?|alarmes?|sirenes?)"
        r"(?: (?:sont|est))?(?: (allume\w*|eteint\w*|acti\w*|declenche\w*|arme\w*))?"
        r"(?: (?:ou|et) (allume\w*|eteint\w*))?(?: (?:actuellement|en ce moment))?$", words
    )
    if not match or not re.fullmatch(
        r"(?:(?:quelles?|quels?|sont|les|la|mes|des|dis|moi|dire|me|peux|tu|"
        r"liste|montre|bonjour|jabfy|de|je|voudrais|savoir|est|ce|que) )*", words[:match.start()]
    ):
        return None
    kind, first, second = match.groups()
    if kind.startswith(("alarme", "sirene")):
        if not first or not first.startswith(("arme", "acti", "declenche")) or second:
            return None
        armed = (first or "").startswith("arme")
        kinds = {"alarm_siren"} if armed or kind.startswith("sirene") else {"alarm_siren", "smoke_sensor"}
        devices = [d for d in context.devices if d.type in kinds]
        if not devices:
            return "Aucun équipement d’alarme correspondant dans la maison."
        active, unknown = [], []
        for d in devices:
            if armed:
                value = {"armed": True, "disarmed": False}.get(d.state.get("state"))
            else:
                value = d.state.get("alarm" if d.type == "alarm_siren" else "smoke")
            if value is True:
                active.append(d.name)
            elif value is not False:
                unknown.append(d.name)
        label = "armée" if armed else "déclenchée"
        reply = f"Alarmes {label}s : {', '.join(active)}." if active else f"Aucune alarme {label} parmi les états connus."
        return reply + (f" État inconnu : {', '.join(unknown)}." if unknown else "")
    lights = [d for d in context.devices if d.type in {"on_off_light", "dimmer_light", "rgb_bulb"}]
    if not lights:
        return "La maison ne contient aucune lampe."
    states = {"ON": "allumée", "OFF": "éteinte"}
    wanted = set()
    for word in (first, second):
        if word:
            if word.startswith(("allum", "acti")):
                wanted.add("ON")
            elif word.startswith("eteint"):
                wanted.add("OFF")
            else:
                return None
    lines = []
    for state, label in states.items():
        if wanted and state not in wanted:
            continue
        names = [d.name for d in lights if d.state.get("state") == state]
        lines.append(f"Lampes {label}s : {', '.join(names)}." if names else f"Aucune lampe signalée {label}.")
    unknown = [d.name for d in lights if d.state.get("state") not in states]
    if unknown:
        lines.append(f"État inconnu : {', '.join(unknown)}.")
    return " ".join(lines)


def executed_reply(device: SimulationDevice, action: str, params: dict) -> str:
    verbs = {"turn_on": "allumé", "turn_off": "éteint", "arm": "armé", "disarm": "désarmé",
             "lock": "verrouillé", "unlock": "déverrouillé", "toggle": "basculé"}
    if action in verbs:
        return f"J’ai {verbs[action]} « {device.name} »."
    label = next(cap.label for cap in device.actions if cap.action == action)
    settings = f" ({json.dumps(params, ensure_ascii=False)})" if params else ""
    return f"J’ai exécuté « {label} » sur « {device.name} »{settings}."

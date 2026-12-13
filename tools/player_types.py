"""Selected-chain type availability against an explicit player's exact inventory."""


def check_types(document, reconstructed, selected, supported=None):
    recipe = next(recipe for recipe in document["recipes"] if (recipe["id"], recipe["revision"]) == selected)
    result = {"scope": "player-type-availability", "recipe": {key: recipe[key] for key in ("id", "revision", "fingerprint")},
              "recipeCompleteness": recipe["completeness"], "status": "met", "requirements": []}
    if recipe["completeness"] == "outline":
        result.update(status="unknown", reason="outline-has-no-complete-chain")
        return result
    inventory = set(map(tuple, supported)) if supported is not None else None
    requirements = {}
    for stage in reconstructed[selected]["stages"]:
        implementation = stage["implementation"]
        key = (implementation["type"], implementation["version"])
        requirements.setdefault(key, []).append(stage["id"])
    for (kind, version), stages in requirements.items():
        status = "unknown" if inventory is None else "met" if (kind, version) in inventory else "unmet"
        result["requirements"].append({"type": kind, "version": version, "stages": stages, "status": status,
                                       "reason": "no-player-type-inventory-supplied" if inventory is None else "supported-type-version" if status == "met" else "unsupported-required-type"})
    statuses = {requirement["status"] for requirement in result["requirements"]}
    result["status"] = "unmet" if "unmet" in statuses else "unknown" if "unknown" in statuses else "met"
    return result

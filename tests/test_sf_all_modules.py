"""A SuccessFactors download always extracts and scores every licensed SF module.

Run 484e1f41 was started with objects=["employee_central"]; run_extraction stored exactly that list in
metadata.modules, the extraction built canonical tables for employee_central only, and run_checks scored one module
of nine. One SF read already pulls every entity set, so a subset buys nothing and leaves eight modules unscored."""

from __future__ import annotations

from unittest.mock import patch

from sap.extraction_plan import MODULES_BY_SYSTEM


def _run(modules, licensed=lambda ms: list(ms), **kw):
    from workers.tasks import run_extraction as mod

    with patch("api.middleware.licence.licensed_modules_of", side_effect=licensed), \
            patch.object(mod, "_acquire_version_lock", return_value=True), \
            patch.object(mod, "_acquire_system_lock", return_value=True), \
            patch.object(mod, "_release_system_lock"), patch.object(mod, "_extract", return_value={}) as extract:
        mod.run_extraction.run("t1", "s1", modules, version_id="v1", **kw)
    return extract.call_args.args[3]


def test_an_sf_subset_download_extracts_every_sf_module():
    assert _run(["employee_central"]) == MODULES_BY_SYSTEM["successfactors"]


def test_the_licence_still_trims_the_widened_sf_list():
    held = ["employee_central", "compensation", "benefits"]
    assert _run(["employee_central"], licensed=lambda ms: [m for m in ms if m in held]) == held


def test_non_sf_and_history_downloads_keep_the_requested_modules():
    assert _run(["material_master"]) == ["material_master"]
    assert _run(["employee_central"], history="full") == ["employee_central"]  # a load extract, not analysed

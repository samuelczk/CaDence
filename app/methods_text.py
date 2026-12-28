"""The text for a paper's methods section, written from what a folder's result files record.

`compose(facts)` only arranges facts into sentences; app/engine.py collects them (from
detection_settings.json, cell_rule.json, cascade_meta.json, each workbook's Summary and
Provenance sheets, the plate map and RESULTS/clumping/clumping.json). A sentence is written
only when its fact was found: nothing here is assumed, and what the program cannot know
(the cells, the microscope) comes back as a list for the person to fill in.

Keep the wording in step with what the pipeline does: when the scientific code changes
what a step means, change the sentence here in the same pull request.
"""
from __future__ import annotations

REFERENCES = {
    "suite2p": "Pachitariu M, Stringer C, Dipoppa M, Schröder S, Rossi LF, Dalgleish H, Carandini M, Harris KD. "
               "Suite2p: beyond 10,000 neurons with standard two-photon microscopy. bioRxiv 2017. "
               "doi:10.1101/061507",
    "cellpose": "Stringer C, Wang T, Michaelos M, Pachitariu M. Cellpose: a generalist algorithm for cellular "
                "segmentation. Nat Methods 2021;18:100-106. doi:10.1038/s41592-020-01018-x",
    "cpsam": "Pachitariu M, Rariden M, Stringer C. Cellpose-SAM: superhuman generalization for cellular "
             "segmentation. bioRxiv 2025. doi:10.1101/2025.04.28.651001",
    "cascade": "Rupprecht P, Carta S, Hoffmann A, Echizen M, Blot A, Kwan AC, Dan Y, Hofer SB, Kitamura K, "
               "Helmchen F, Friedrich RW. A database and deep learning toolbox for noise-optimized, generalized "
               "spike inference from calcium imaging. Nat Neurosci 2021;24:1324-1337. "
               "doi:10.1038/s41593-021-00895-5",
    "sttc": "Cutts CS, Eglen SJ. Detecting pairwise correlations in spike trains: an objective comparison of "
            "methods and application to the study of retinal waves. J Neurosci 2014;34:14288-14303. "
            "doi:10.1523/JNEUROSCI.2767-14.2014",
}
PICTURE = {"meanImg": "the movie's average picture", "max_proj": "the movie's maximum-projection picture",
           "meanImgE": "the movie's enhanced average picture"}


def spell(values, digits=3, unit="") -> str:
    """One value, or the range of several, as words. '' when there is none."""
    vals = [v for v in values if v is not None]
    if not vals:
        return ""
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        lo, hi = min(vals), max(vals)
        f = lambda x: f"{round(float(x), digits):g}"
        return (f(lo) if f(lo) == f(hi) else f"{f(lo)} to {f(hi)}") + unit
    names = sorted({str(v) for v in vals})
    return (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]) + unit


def compose(f: dict) -> dict:
    """{"text": the paragraphs, "fill": what to add by hand, "notes": cautions}."""
    refs, fill, notes, paras = [], [], [], []
    cite = lambda key: (refs.append(key) if key not in refs else None)
    fill.append("The cells: line, how they were made and grown, their age on the day of filming.")
    fill.append(f"The sensor: how {f.get('sensor') or 'it'} got into the cells (virus, amount, days before filming).")
    fill.append("The microscope: maker and model, objective, camera, light source and filter, exposure time, "
                "and the temperature and medium during filming.")

    # ── the movies ──
    n, wells = f["n_rec"], f.get("n_wells")
    what = f"{n} movie{'s' if n != 1 else ''}"
    if wells and wells != n:
        what += f" from {wells} well{'s' if wells != 1 else ''}, {spell(f.get('per_well', []))} places per well"
    s = (f"Calcium movies ({what}; {spell(f['minutes'], 2)} min each at {spell(f['fps'], 1)} frames per second"
         + (f", {spell(f['um_per_px'], 3)} µm per pixel" if f.get("um_per_px") else "") + ") "
         f"were analyzed with CaDence {f['version']} (https://github.com/samuelczk/CaDence).")
    if f.get("trimmed_s"):
        s += (f" Cells were found on the whole movies; activity was measured without the first "
              f"{f['trimmed_s']:g} s of each movie, where fluorescence fades quickly after the light comes on.")
    if f.get("dark_frames"):
        s += (f" In {f['dark_frames']} movie{'s' if f['dark_frames'] != 1 else ''}, up to "
              f"{f['dark_max']} dark final frame{'s' if f['dark_max'] != 1 else ''} were dropped.")
    paras.append(s)

    # ── cells ──
    d = f.get("det") or {}
    if d:
        cite("suite2p"); cite("cellpose")
        s2p = f"Suite2p{' ' + f['versions']['suite2p'] if f['versions'].get('suite2p') else ''}"
        cp = f"Cellpose{' ' + f['versions']['cellpose'] if f['versions'].get('cellpose') else ''}"
        model = spell(d.get("cellpose_model", []))
        sam = "cpsam" in {str(x) for x in d.get("cellpose_model", [])}
        if sam:
            cite("cpsam")
        px, um = spell(d.get("diameter_px", []), 1), spell(d.get("diameter_um", []), 1)
        size = f"{px} pixels" + (f" ({um} µm)" if um else "") if px else (f"{um} µm" if um else "")
        s = (f"Each movie was corrected for movement and cell outlines were drawn with {s2p} (Pachitariu et al., "
             f"2017), using its anatomical detection: {cp}" + (f", model {model}" if model else "")
             + (" (Stringer et al., 2021; Pachitariu et al., 2025) applied to " if sam else " (Stringer et al., 2021) applied to ")
             + (" or ".join(sorted({PICTURE.get(str(x), str(x)) for x in d.get("img", [])})) or "a summary picture")
             + (f", with an expected cell diameter of {size}" if size else "")
             + (f", a cell-probability threshold of {spell(d['cellprob_threshold'])}" if d.get("cellprob_threshold") else "")
             + (f" and a flow threshold of {spell(d['flow_threshold'])}" if d.get("flow_threshold") else "") + ".")
        if f.get("min_diameter_um"):
            s += (f" Every outline with an equivalent diameter of at least {spell(f['min_diameter_um'])} µm was "
                  "kept as a cell; Suite2p's own cell classifier was not used."
                  + ("" if f.get("px_from_file", True) else " The image files did not record their pixel size, "
                     "so the pixel size of the cell setting was used."))
        paras.append(s)
        if len(d.get("diameter_px", [])) > 1 or len(d.get("cellpose_model", [])) > 1:
            notes.append("The movies in this folder were not all analyzed with the same cell settings. "
                         "The text gives the range; analyze them again with one setting before publishing.")

    # ── brightness and firing ──
    s = ""
    if f.get("neuropil"):
        s = (f"Each cell's fluorescence was corrected for the fluorescence of its surroundings (neuropil "
             f"coefficient {spell(f['neuropil'])}) and expressed as ΔF/F0, where F0 is "
             + (f"the {spell(f['f0_percentile'])}th percentile" if f.get("f0_percentile") else "a low percentile")
             + " of the trace in a sliding window "
             "(30 s, or a quarter of the movie when that is shorter)"
             + ("; movies shorter than 2 min were first corrected for bleaching with a fitted exponential"
                if f.get("short") else "") + ".")
    src = " ".join(sorted(f.get("event_sources", [])))
    c = f.get("cascade") or {}
    if "CASCADE" in src and c:
        cite("cascade")
        s += (f" Firing was inferred with CASCADE (Rupprecht et al., 2021) using the pretrained model "
              f"{spell(c['model'])}"
              + (f"; because that model expects {spell(c['rate'], 1)} Hz, traces were resampled from "
                 f"{spell(c['input_fps'], 1)} Hz first" if c.get("resampled") else "")
              + ". ")
        s += ("Firing events were taken from the inferred spike probabilities with CASCADE's calibrated "
              "discrete-spike method." if "discrete" in src else
              "Firing events were taken from the inferred spike probabilities with a threshold.")
        if "THRESHOLD" in src:
            notes.append("Some movies used the fallback threshold method instead of CASCADE's calibrated "
                         "discrete spikes. Their firing counts are not comparable with the others.")
    elif src:
        s += (f" Firing events were detected as peaks in ΔF/F0 rising at least "
              f"{spell(f.get('threshold_std', []))} standard deviations of the trace's noise above its baseline"
              ", at least 1 s apart (no spike-inference model exists for this sensor).")
    if len(f.get("event_sources", [])) > 1:
        notes.append("The movies in this folder do not all count firing the same way (" + "; ".join(
            sorted(f["event_sources"])) + "). Their numbers cannot be compared.")
    s += " A cell counted as active if it had at least one event."
    paras.append(s.strip())

    # ── firing together ──
    if f.get("sttc_window"):
        cite("sttc")
        s = (f"How much cells fired together was measured with the spike time tiling coefficient (STTC; Cutts "
             f"and Eglen, 2014) with a window of ±{spell(f['sttc_window'])} s, averaged over all pairs of cells "
             f"with at least {spell(f.get('sttc_min_events', []))} events each.")
        k = f.get("consts") or {}
        s += (" Its chance level came from surrogate data in which each cell's events were shifted in time by "
              "a random amount"
              + (f" ({k['n_sttc_shuffles']} surrogates)" if k.get("n_sttc_shuffles") else "")
              + "; the measured value, how far it lies above that chance level, and a z-score are reported"
              + (f", with a 95% interval from resampling cells ({spell(f['boot'])} times)" if f.get("boot") else "")
              + ".")
        if f.get("coactivity_window"):
            s += (f" A network burst was a peak in the share of active cells firing within {spell(f['coactivity_window'])} s "
                  "of each other that rose above "
                  + (f"the {k['network_sig_percentile']}th percentile of the peaks in " if k.get("network_sig_percentile") else "")
                  + (f"{k['n_network_shuffles']} " if k.get("n_network_shuffles") else "")
                  + "surrogates in which each cell was shifted in time by a random amount; burst lengths were "
                    "corrected for the width of that window.")
        paras.append(s)

    # ── clumping ──
    cl = f.get("clumping")
    if cl:
        st = cl["settings"]
        paras.append(
            "How clumped the cells were was measured on each movie's average picture. The picture was divided "
            f"by its local background (the {st['background_percentile']:g}th percentile in a "
            f"{st['background_window_um']:g} µm window); pixels brighter than the background by more than "
            f"{st['bright_noise_multiple']:g} times the picture's noise counted as cell material; a clump was a "
            f"connected area of at least {st['min_clump_area_um2']:g} µm² in which at least "
            f"{st['clump_density'] * 100:g}% of the pixels within about {st['density_sigma_um']:g} µm were cell "
            "material. The number reported is the share of cell material inside clumps "
            f"(CaDence clumping measure, version {cl['version']}).")

    # ── wells and statistics ──
    cmp, s = f.get("comparison"), ""
    if wells and wells != n:
        s = (f"The places filmed in one well were combined into one value per well (cells and events summed; "
             f"synchrony averaged over cell pairs within each place), so that the sample size is the number of "
             f"wells. Synchrony and burst measures used only places with at least {f['min_active']} active cells.")
    if cmp:
        groups = " and ".join(f"{g} (n = {k})" for g, k in zip(cmp["names"], cmp["counts"]))
        unit = "wells" if wells else "recordings"
        s += (f" Groups were compared {'well by well' if wells else 'recording by recording'}: {groups} {unit}"
              + (f", only where {cmp['only']['layer']} was {cmp['only']['value']}" if cmp.get("only") else "") + ". ")
        s += ("Each measure was compared with Welch's unpaired two-sided t-test; p-values are given both as they "
              "are and with the Bonferroni correction for the number of measures tested." if wells else
              "The two groups are reported side by side with the difference between their means.")
        if cmp.get("left_out"):
            s += (" Left out before comparing: " + "; ".join(
                f"{u} ({why or 'no reason recorded'})" for u, why in sorted(cmp["left_out"].items())) + ".")
        s += (" All wells of this comparison were on one plate, so it shows a difference between these wells; "
              "whether it repeats takes further plates.")
    else:
        fill.append("The comparison: which wells were which group, how many, and the test. Make the comparison "
                    "under \"Compare my groups\" first and this text will say it.")
    if s.strip():
        paras.append(s.strip())

    text = "\n\n".join(paras)
    if refs:
        text += "\n\nReferences\n" + "\n".join(REFERENCES[k] for k in refs)
    return {"text": text, "fill": fill, "notes": notes}

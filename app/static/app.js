/* BATON — single-ritual front end. Vanilla JS, no build step, no dependencies. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const MAX_SECONDS = 90;

  const state = {
    mode: null,          // 'live' | 'sample'
    sampleId: null,
    sessionId: null,
    sample: null,
    transcript: "",
    cards: [],
    dropped: [],
    contradictions: [],
    questions: [],
    answers: {},
    applied: [],
    cardsAfter: null,
    recurrence: { alerts: [] },
    brief: null,
    quiz: null,
    meta: {},
    audioUrl: null,
    briefAudioUrl: null,
    interviewSent: false,
    selectedCardId: null,
    quizSelected: null,
    quizTimer: null,
    signedInfo: null,
    recorder: null,
    stream: null,
    chunks: [],
    recStart: 0,
    recInt: null,
    audioCtx: null,
    raf: 0,
    previewAudio: null,
  };

  // ---------- tiny helpers ----------

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function toast(msg, ms) {
    const el = $("toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, ms || 4200);
  }

  async function api(path, opts) {
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new Error("Network error — check your connection and try again.");
    }
    if (!res.ok) {
      let detail = "Something went wrong (" + res.status + ")";
      try {
        const j = await res.json();
        if (j && j.detail) detail = typeof j.detail === "string" ? j.detail : "Request failed.";
      } catch (_) { /* ignore */ }
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }
    return res.json();
  }

  function fmtTime(sec) {
    sec = Math.max(0, Math.floor(sec));
    return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
  }

  const statusLabel = { open: "OPEN", monitoring: "MONITORING", closed: "CLOSED" };
  const kindLabel = { leak: "leak", noise: "noise", vibration: "vibration", temperature: "temperature", electrical: "electrical", quality: "quality", jam: "jam", other: "note" };

  // ---------- view / panel control ----------

  const PANELS = ["stepLoading", "stepCards", "stepReceive", "stepQuiz", "stepSigned"];

  function showView(which) {
    $("view-home").hidden = which !== "home";
    $("view-ritual").hidden = which !== "ritual";
    window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
  }

  function showPanel(id) {
    PANELS.forEach((p) => { $(p).hidden = p !== id; });
  }

  function setStep(active) {
    const order = ["pass", "cards", "receive", "quiz"];
    const idx = order.indexOf(active);
    document.querySelectorAll(".stepper .step").forEach((el) => {
      const i = order.indexOf(el.dataset.step);
      el.classList.toggle("done", idx >= 0 && i < idx);
      el.classList.toggle("active", i === idx);
    });
  }

  function setNote(text, btnLabel, onClick) {
    const box = $("ritualNote");
    if (!text) { box.hidden = true; box.innerHTML = ""; return; }
    box.innerHTML = "<span>" + esc(text) + "</span>";
    if (btnLabel && onClick) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = btnLabel;
      b.addEventListener("click", onClick);
      box.appendChild(b);
    }
    box.hidden = false;
  }

  function showLoading(title, steps) {
    $("loadingTitle").textContent = title;
    const ul = $("loadingSteps");
    ul.innerHTML = steps.map((s, i) => '<li data-i="' + i + '" class="' + (i === 0 ? "active" : "") + '">' + esc(s) + "</li>").join("");
    showPanel("stepLoading");
    showView("ritual");
    const started = Date.now();
    const tick = setInterval(() => {
      const items = ul.querySelectorAll("li");
      if (!items.length) return;
      const elapsed = Date.now() - started;
      const i = Math.min(items.length - 1, Math.floor(elapsed / 950));
      items.forEach((li, k) => {
        li.classList.toggle("done", k < i);
        li.classList.toggle("active", k === i);
      });
    }, 220);
    return {
      finish() { clearInterval(tick); ul.querySelectorAll("li").forEach((li) => { li.classList.remove("active"); li.classList.add("done"); }); },
      stop() { clearInterval(tick); },
    };
  }

  // ---------- HOME ----------

  async function initHome() {
    loadHealth();
    loadSamples();
  }

  async function loadHealth() {
    const chip = $("healthChip");
    try {
      const h = await api("/api/health");
      if (h.keyConfigured) {
        chip.textContent = "● Gemini online · free tier";
        chip.style.color = "#a7f3c2";
      } else {
        chip.textContent = "○ API key not set";
        chip.style.color = "#ffc4c4";
      }
    } catch (e) {
      chip.textContent = "○ server unreachable";
      chip.style.color = "#ffc4c4";
    }
  }

  async function loadSamples() {
    const list = $("sampleList");
    try {
      const data = await api("/api/samples");
      if (!data.samples || !data.samples.length) {
        list.innerHTML = '<p class="muted">No recorded shifts bundled yet.</p>';
        return;
      }
      list.innerHTML = data.samples.map((s, i) => `
        <div class="sample-card" role="button" tabindex="0" data-sample="${esc(s.id)}" aria-label="Start recorded shift: ${esc(s.title)}">
          <div class="sample-top">
            <span class="sample-index">SHIFT ${String(i + 1).padStart(2, "0")}</span>
            <span class="chip chip-soft">${s.cards} card${s.cards === 1 ? "" : "s"}${s.seconds ? " · " + Math.round(s.seconds) + "s" : ""}</span>
          </div>
          <div class="sample-title">${esc(s.title)}</div>
          <div class="sample-blurb">${esc(s.blurb)}</div>
          <div class="sample-foot">
            <button type="button" class="sample-preview" data-preview="${esc(s.audio_url)}">▶ hear recording</button>
            <span class="sample-go">Start ritual →</span>
          </div>
        </div>`).join("");
      list.querySelectorAll(".sample-card").forEach((card) => {
        card.addEventListener("click", (ev) => {
          if (ev.target.closest(".sample-preview")) return;
          startSample(card.dataset.sample);
        });
        card.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); startSample(card.dataset.sample); }
        });
      });
      list.querySelectorAll(".sample-preview").forEach((btn) => {
        btn.addEventListener("click", (ev) => { ev.stopPropagation(); togglePreview(btn); });
      });
    } catch (e) {
      list.innerHTML = "";
      toast(e.message);
    }
  }

  function togglePreview(btn) {
    const url = btn.dataset.preview;
    if (state.previewAudio && !state.previewAudio.paused && state.previewAudio.dataset.url === url) {
      state.previewAudio.pause();
      btn.textContent = "▶ hear recording";
      return;
    }
    if (state.previewAudio) state.previewAudio.pause();
    document.querySelectorAll(".sample-preview").forEach((b) => { b.textContent = "▶ hear recording"; });
    if (!state.previewAudio) {
      state.previewAudio = new Audio();
      state.previewAudio.addEventListener("ended", () => {
        document.querySelectorAll(".sample-preview").forEach((b) => { b.textContent = "▶ hear recording"; });
      });
    }
    state.previewAudio.src = url;
    state.previewAudio.dataset.url = url;
    state.previewAudio.play().then(() => { btn.textContent = "■ stop"; }).catch(() => toast("Could not play the recording."));
  }

  // ---------- RECORDING ----------

  function pickMime() {
    if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return "";
    const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
    return candidates.find((c) => MediaRecorder.isTypeSupported(c)) || "";
  }

  async function startRecording() {
    if (state.recorder && state.recorder.state !== "inactive") return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      toast("This browser cannot record audio here. Upload an audio file or try a recorded shift.");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      toast("Microphone unavailable (" + (err && err.name ? err.name : "denied") + "). Upload an audio file or tap a recorded shift.", 6000);
      return;
    }
    state.stream = stream;
    state.chunks = [];
    const mime = pickMime();
    let rec;
    try {
      rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch (err) {
      toast("Could not start the recorder: " + err.message);
      stopStream();
      return;
    }
    state.recorder = rec;
    rec.ondataavailable = (e) => { if (e.data && e.data.size) state.chunks.push(e.data); };
    rec.onstop = () => finishRecording(rec.mimeType || mime || "audio/webm");
    rec.start(250);

    state.recStart = Date.now();
    $("passBtn").classList.add("recording");
    $("recordPanel").hidden = false;
    $("recState").textContent = "Recording…";
    $("recTimer").textContent = "0:00";
    $("recStop").disabled = false;
    buildWaveBars();
    startWave(stream);
    clearInterval(state.recInt);
    state.recInt = setInterval(() => {
      const el = (Date.now() - state.recStart) / 1000;
      $("recTimer").textContent = fmtTime(el);
      if (el >= MAX_SECONDS) stopRecording();
      else if (el >= MAX_SECONDS - 10) $("recHint").textContent = "10 seconds left — wrap up your handover.";
    }, 200);
  }

  function buildWaveBars() {
    const wave = $("wave");
    wave.innerHTML = "";
    for (let i = 0; i < 28; i++) {
      const s = document.createElement("span");
      s.style.height = "8%";
      wave.appendChild(s);
    }
  }

  function startWave(stream) {
    cancelAnimationFrame(state.raf);
    const bars = Array.from($("wave").children);
    let analyser = null, data = null;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      state.audioCtx = state.audioCtx || new AC();
      const src = state.audioCtx.createMediaStreamSource(stream);
      analyser = state.audioCtx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      data = new Uint8Array(analyser.frequencyBinCount);
    } catch (_) { analyser = null; }
    const draw = () => {
      if (analyser && data) {
        analyser.getByteFrequencyData(data);
        bars.forEach((b, i) => {
          const v = data[i % data.length] / 255;
          b.style.height = Math.max(6, Math.round(v * 100)) + "%";
        });
      } else {
        bars.forEach((b) => { b.style.height = Math.round(12 + Math.random() * 70) + "%"; });
      }
      state.raf = requestAnimationFrame(draw);
    };
    draw();
  }

  function stopStream() {
    if (state.stream) {
      state.stream.getTracks().forEach((t) => t.stop());
      state.stream = null;
    }
    cancelAnimationFrame(state.raf);
  }

  function stopRecording() {
    if (!state.recorder || state.recorder.state === "inactive") return;
    $("recStop").disabled = true;
    $("recState").textContent = "Finishing…";
    clearInterval(state.recInt);
    try { state.recorder.stop(); } catch (_) { /* ignore */ }
  }

  function cancelRecording() {
    clearInterval(state.recInt);
    if (state.recorder && state.recorder.state !== "inactive") {
      state.recorder.onstop = null;
      try { state.recorder.stop(); } catch (_) { /* ignore */ }
    }
    stopStream();
    state.chunks = [];
    $("passBtn").classList.remove("recording");
    $("recordPanel").hidden = true;
  }

  function finishRecording(mime) {
    stopStream();
    clearInterval(state.recInt);
    $("passBtn").classList.remove("recording");
    $("recordPanel").hidden = true;
    const type = (mime || "audio/webm").split(";")[0];
    const blob = new Blob(state.chunks, { type });
    state.chunks = [];
    const secs = (Date.now() - state.recStart) / 1000;
    if (blob.size < 300 || secs < 1.0) {
      toast("That recording was too short. Hold the button for at least a couple of seconds.");
      return;
    }
    if (blob.size > 4 * 1024 * 1024) {
      toast("That recording is over 4 MB. Keep it under about 90 seconds.");
      return;
    }
    processAudio(blob, "handover." + (type.split("/")[1] || "webm"));
  }

  // ---------- LIVE HANDOVER ----------

  async function processAudio(blob, filename) {
    resetRitual();
    setNote("");
    let localAudioUrl = null;
    try { localAudioUrl = URL.createObjectURL(blob); } catch (_) { localAudioUrl = null; }
    const loading = showLoading("Listening back…", [
      "Transcribing with " + "gemini-transcribe-1",
      "Structuring evidence-backed cards with gemini-3.5-flash-lite",
      "Writing the questions the next shift would ask",
      "Checking past shifts with gemini-embedding-2",
    ]);
    setStep("pass");
    try {
      const fd = new FormData();
      fd.append("audio", blob, filename);
      const res = await api("/api/handover", { method: "POST", body: fd });
      loading.finish();
      applyHandoverPayload(res, "live", localAudioUrl);
    } catch (e) {
      loading.stop();
      showPanel("stepCards");
      $("stepCards").hidden = true;
      showView("home");
      toast(e.message, 6000);
    }
  }

  async function runSampleLive(sampleId) {
    resetRitual();
    const loading = showLoading("Running this recording through Gemini live…", [
      "Transcribing the bundled recording",
      "Structuring evidence-backed cards",
      "Writing next-shift questions",
      "Checking past shifts",
    ]);
    setStep("pass");
    try {
      const res = await api("/api/samples/" + encodeURIComponent(sampleId) + "/live", { method: "POST" });
      loading.finish();
      applyHandoverPayload(res, "live", res.audio_url || null);
      setNote("Live run on the bundled recording — every card above came from a fresh Gemini call just now.", null, null);
    } catch (e) {
      loading.stop();
      showView("home");
      setNote("");
      toast(e.message, 6000);
    }
  }

  function applyHandoverPayload(res, mode, localAudioUrl) {
    state.mode = mode;
    state.sessionId = res.session_id || null;
    state.transcript = res.transcript || "";
    state.cards = (res.structure && res.structure.cards) || [];
    state.dropped = (res.structure && res.structure.dropped) || [];
    state.contradictions = (res.structure && res.structure.contradictions) || [];
    state.questions = res.questions || [];
    state.answers = {};
    state.applied = [];
    state.cardsAfter = null;
    state.recurrence = res.recurrence || { alerts: [] };
    state.brief = null;
    state.quiz = null;
    state.briefAudioUrl = null;
    state.audioUrl = localAudioUrl || res.audio_url || null;
    state.meta = res.meta || {};
    state.interviewSent = false;
    renderCardsStep();
    setStep("cards");
    showPanel("stepCards");
    showView("ritual");
  }

  // ---------- SAMPLE ----------

  async function startSample(sampleId) {
    resetRitual();
    const loading = showLoading("Loading the recorded shift…", ["Fetching the cached Gemini run"]);
    setStep("pass");
    try {
      const sample = await api("/api/samples/" + encodeURIComponent(sampleId));
      loading.finish();
      state.mode = "sample";
      state.sampleId = sampleId;
      state.sample = sample;
      state.transcript = sample.transcript || "";
      state.cards = (sample.structure && sample.structure.cards) || [];
      state.dropped = (sample.structure && sample.structure.dropped) || [];
      state.contradictions = (sample.structure && sample.structure.contradictions) || [];
      state.questions = sample.questions || [];
      state.answers = {};
      (sample.interview && sample.interview.answers || []).forEach((a) => { state.answers[a.question_id] = a.answer; });
      state.applied = [];
      state.cardsAfter = sample.cards_after || null;
      state.recurrence = sample.recurrence || { alerts: [] };
      state.brief = sample.brief || null;
      state.briefAudioUrl = (sample.brief && sample.brief.audio_url) || null;
      state.quiz = sample.quiz || null;
      state.audioUrl = sample.audio_url || null;
      state.meta = sample.meta || {};
      state.sessionId = null;
      state.interviewSent = false;
      const when = sample.generated_at ? " (generated " + sample.generated_at + " KST)" : "";
      setNote("Replaying a real Gemini run recorded" + when + ". The read-back quiz is graded live.", "Run live through Gemini now", () => runSampleLive(sampleId));
      renderCardsStep();
      setStep("cards");
      showPanel("stepCards");
      showView("ritual");
    } catch (e) {
      loading.stop();
      showView("home");
      toast(e.message, 6000);
    }
  }

  // ---------- STEP 2: CARDS + INTERVIEW ----------

  function recurrenceForCard(cardId) {
    return (state.recurrence.alerts || []).find((a) => a.card_id === cardId) || null;
  }

  function cardHtml(card, opts) {
    opts = opts || {};
    const alert = recurrenceForCard(card.id);
    const applied = state.applied.find((a) => a.card_id === card.id);
    const badges = [];
    if (alert) badges.push('<span class="badge badge-recur">↻ ' + alert.shifts_in_row + 'th shift in a row</span>');
    if (card.needs_confirmation) badges.push('<span class="badge badge-confirm">⚠ Needs confirmation</span>');
    if (applied) badges.push('<span class="badge badge-updated">✓ Updated by interview</span>');
    const missing = (card.missing || []).filter((m) => m !== "station");
    const station = card.station ? '<span class="card-station">· ' + esc(card.station) + '</span>' : "";
    const chips = [
      '<span class="chip chip-' + esc(card.status) + '">' + esc(statusLabel[card.status] || card.status) + "</span>",
      '<span class="chip chip-sev-' + esc(card.severity) + '">' + esc(String(card.severity || "").toUpperCase()) + "</span>",
      '<span class="chip chip-kind">' + esc(kindLabel[card.kind] || card.kind) + "</span>",
    ];
    const answers = (card.answers || []).map((a) =>
      '<div class="card-answer"><div class="q">' + esc(a.question) + '</div><div class="a">' + esc(a.answer) + "</div></div>"
    ).join("");
    const selectable = opts.selectable ? " selectable" : "";
    const selected = opts.selectedId === card.id ? " selected" : "";
    const clickAttr = opts.selectable ? ' data-card="' + esc(card.id) + '" tabindex="0" role="button"' : "";
    return `
      <article class="baton-card${selectable}${selected}${card.needs_confirmation ? " confirm" : ""}"${clickAttr}>
        ${badges.length ? '<div class="card-badges">' + badges.join("") + "</div>" : ""}
        <div class="card-top">
          <span class="card-eq">${esc(card.equipment || "Equipment not named")}</span>${station}
          <span class="card-chips">${chips.join("")}</span>
        </div>
        <p class="card-symptom">${esc(card.symptom)}</p>
        <blockquote class="card-quote">${esc(card.quote)}</blockquote>
        <div class="card-facts">
          ${card.action_taken ? "<span><b>Already done:</b> " + esc(card.action_taken) + "</span>" : '<span class="card-missing">Not said: action taken</span>'}
          ${missing.filter((m) => m !== "action_taken").map((m) => '<span class="card-missing">Not said: ' + esc(m) + "</span>").join("")}
          <span title="Model confidence that the card is stated in the transcript">confidence <b>${Number(card.confidence || 0).toFixed(2)}</b></span>
        </div>
        ${answers ? '<div class="card-answers">' + answers + "</div>" : ""}
      </article>`;
  }

  function renderCardsStep() {
    const cards = state.cards || [];
    const hasCards = cards.length > 0;
    $("offTopicBox").hidden = hasCards;
    $("cardsList").innerHTML = cards.map((c) => cardHtml(c)).join("");
    $("cardsTitle").textContent = hasCards ? "Your handover, as evidence-backed cards" : "Nothing to hand over — and that is the point";
    $("cardsSub").textContent = hasCards
      ? "Every card keeps the technician's own words. A card without a verbatim quote is thrown away by the server, not by the model."
      : "This recording had no shift-handover content, so BATON made zero cards instead of guessing.";

    // original recording player
    if (state.audioUrl) {
      const a = $("origAudio");
      a.src = state.audioUrl;
      $("audioReview").hidden = false;
    } else {
      $("audioReview").hidden = true;
    }

    // transcript
    $("transcriptBody").textContent = state.transcript || "(no speech detected in this recording)";
    const words = (state.transcript || "").trim() ? state.transcript.trim().split(/\s+/).length : 0;
    $("transcriptCount").textContent = words ? words + " words" : "empty";
    $("transcriptBody").hidden = true;
    $("transcriptToggle").setAttribute("aria-expanded", "false");

    // contradiction note
    const cbox = $("contradictionNote");
    if (state.contradictions && state.contradictions.length) {
      const cc = state.contradictions[0];
      const names = cc.cards.map((id) => {
        const c = cards.find((x) => x.id === id);
        return c ? (c.equipment || c.symptom) : id;
      }).join(" / ");
      cbox.textContent = "The technician said both “closed” and “still an issue” about " + names + ". Both cards are marked Needs confirmation — the question below asks which is true.";
      cbox.hidden = false;
    } else {
      cbox.hidden = true;
    }

    // dropped note
    const dbox = $("droppedNote");
    if (state.dropped && state.dropped.length) {
      const lines = state.dropped.slice(0, 4).map((d) => {
        if (d.reason === "quote_not_in_transcript") return "“" + esc(d.quote || d.symptom || "") + "” — no supporting words in the transcript, so no card was made.";
        if (d.reason === "invalid_field") return "“" + esc(d.quote || d.symptom || "") + "” — a field was outside the allowed vocabulary.";
        if (d.reason === "no_handover") return "“" + esc(d.quote || "") + "” — not handover content.";
        if (d.reason === "no_speech") return "No speech detected in the recording.";
        return esc(d.detail || d.reason);
      });
      dbox.innerHTML = "<b>Guardrail:</b> " + lines.join("<br>");
      dbox.hidden = false;
    } else {
      dbox.hidden = true;
    }

    // interview
    renderInterview();

    // footer buttons
    $("toReceiveBtn").textContent = hasCards ? "Hand the baton to the next shift →" : "Start over";
    $("toReceiveBtn").disabled = false;
    $("toReceiveBtn").dataset.empty = hasCards ? "0" : "1";
  }

  function renderInterview() {
    const box = $("interviewBox");
    const questions = state.questions || [];
    if (!questions.length || !state.cards.length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const byCard = {};
    state.cards.forEach((c) => { byCard[c.id] = c; });
    const mode = state.mode;
    const ql = $("questionList");
    ql.innerHTML = questions.map((q, i) => {
      const card = byCard[q.target_card_id] || {};
      const target = card.equipment || card.symptom || q.target_card_id;
      const val = state.answers[q.id] || "";
      let answerHtml;
      if (mode === "sample") {
        answerHtml = '<div class="scripted-answer" data-q="' + esc(q.id) + '"><span class="who">Outgoing shift answered</span><span>' + esc(val || "(no answer recorded)") + "</span></div>";
      } else {
        answerHtml = `
          <div class="question-answer-row">
            <input type="text" data-q="${esc(q.id)}" placeholder="Answer like you would to the next shift…" value="${esc(val)}" aria-label="Answer to: ${esc(q.question)}">
          </div>
          <div class="quick-chips">
            <button type="button" class="quick-chip" data-q="${esc(q.id)}" data-a="Yes, it is still open.">Yes, still open</button>
            <button type="button" class="quick-chip" data-q="${esc(q.id)}" data-a="No, it is closed now.">No, it is closed now</button>
            <button type="button" class="quick-chip" data-q="${esc(q.id)}" data-a="I am watching it for now.">I'm watching it</button>
          </div>`;
      }
      return `
        <div class="question-item">
          <div class="question-row">
            <span class="question-badge">${esc(q.id)} → ${esc(target)}</span>
            <span class="question-text">${esc(q.question)}</span>
          </div>
          ${answerHtml}
        </div>`;
    }).join("");

    ql.querySelectorAll("input[data-q]").forEach((inp) => {
      inp.addEventListener("input", () => {
        state.answers[inp.dataset.q] = inp.value;
        updateAttachButton();
      });
    });
    ql.querySelectorAll(".quick-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.answers[chip.dataset.q] = chip.dataset.a;
        const inp = ql.querySelector('input[data-q="' + chip.dataset.q + '"]');
        if (inp) inp.value = chip.dataset.a;
        updateAttachButton();
      });
    });

    const attach = $("attachBtn");
    const appliedBox = $("appliedList");
    if (state.applied && state.applied.length) {
      appliedBox.innerHTML = state.applied.map((a) => {
        const parts = [];
        if (a.status) parts.push("status → " + esc(a.status));
        if (a.action_taken) parts.push("action taken: " + esc(a.action_taken));
        if (a.note) parts.push(esc(a.note));
        return '<div class="applied-item">✓ ' + esc(a.card_id) + " · " + parts.join(" · ") + ' — <span class="ev">“' + esc(a.evidence) + "”</span></div>";
      }).join("");
      appliedBox.hidden = false;
      attach.textContent = mode === "sample" ? "Answers applied ✓" : "Answers attached ✓ (attach again if you edit)";
    } else {
      appliedBox.hidden = true;
      attach.textContent = mode === "sample" ? "Show what the night shift learned" : "Attach answers to cards";
    }
    // Never pre-apply the scripted sample answers until the visitor taps.
    if (mode === "sample" && state.interviewSent) {
      attach.textContent = "Answers applied ✓";
    }
    updateAttachButton();
  }

  function updateAttachButton() {
    const btn = $("attachBtn");
    if (state.mode === "sample") {
      btn.disabled = state.interviewSent || !(state.questions || []).length;
      return;
    }
    const any = (state.questions || []).some((q) => (state.answers[q.id] || "").trim().length > 0);
    btn.disabled = !any;
  }

  async function attachAnswers() {
    const btn = $("attachBtn");
    if (state.mode === "sample") {
      state.interviewSent = true;
      if (state.cardsAfter) state.cards = state.cardsAfter;
      state.applied = (state.sample && state.sample.interview && state.sample.interview.applied) || [];
      renderCardsStep();
      return;
    }
    const answers = (state.questions || [])
      .map((q) => ({ question_id: q.id, answer: (state.answers[q.id] || "").trim() }))
      .filter((a) => a.answer);
    if (!answers.length) return;
    btn.disabled = true;
    btn.textContent = "Reading your answers…";
    try {
      const res = await api("/api/interview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.sessionId,
          transcript: state.transcript,
          cards: state.cards,
          questions: state.questions,
          answers,
        }),
      });
      state.cards = res.cards || state.cards;
      state.applied = res.applied || [];
      state.interviewSent = true;
      renderCardsStep();
      if (!state.applied.length) toast("Answers noted on the cards — no status changed.");
    } catch (e) {
      toast(e.message, 5000);
      updateAttachButton();
    }
  }

  async function toReceive() {
    if ($("toReceiveBtn").dataset.empty === "1") { resetToHome(); return; }
    if (state.mode === "sample") {
      if (!state.brief || !state.quiz) { toast("This sample is missing its cached brief."); return; }
      renderReceive();
      setStep("receive");
      showPanel("stepReceive");
      return;
    }
    const loading = showLoading("Handing over to the next shift…", [
      "Writing the 20-second briefing script",
      "Voicing it with gemini-3.8-flash-tts",
      "Building your read-back quiz",
    ]);
    try {
      if (!state.brief) {
        const briefRes = await api("/api/brief", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: state.sessionId, cards: state.cards }),
        });
        state.brief = briefRes;
        state.briefAudioUrl = briefRes.audio_url || briefRes.audio_data_url || null;
      }
      if (!state.quiz) {
        const quizRes = await api("/api/quiz", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: state.sessionId, cards: state.cards }),
        });
        state.quiz = quizRes.quiz;
        state.quizTicket = quizRes.ticket || null;
      }
      loading.finish();
      if (!state.quiz) { toast("No quiz could be built for this handover."); }
      renderReceive();
      setStep("receive");
      showPanel("stepReceive");
    } catch (e) {
      loading.stop();
      showPanel("stepCards");
      toast(e.message, 6000);
    }
  }

  // ---------- STEP 3: RECEIVE ----------

  function renderReceive() {
    // recurrence banner
    const alerts = (state.recurrence && state.recurrence.alerts) || [];
    const banner = $("recurrenceBanner");
    if (alerts.length) {
      const top = alerts[0];
      const ev = (top.evidence || []).map((e) =>
        '<div class="rb-ev"><b>' + esc(e.shift) + "</b><span>“" + esc(e.quote) + "” · similarity " + Number(e.similarity).toFixed(2) + "</span></div>"
      ).join("");
      banner.innerHTML = `
        <div class="rb-title">↻ ${top.shifts_in_row}th shift in a row — ${esc(top.equipment)}</div>
        <div class="rb-sub">${esc(top.symptom)} has survived ${top.shifts_in_row - 1} handovers. It is not a new problem; it is an unresolved one.</div>
        <div class="rb-evidence">${ev}</div>`;
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }

    // brief player
    const script = (state.brief && state.brief.script) || { sentences: [] };
    const audio = $("briefAudio");
    if (state.briefAudioUrl) {
      audio.src = state.briefAudioUrl;
      $("briefMeta").textContent = "Gemini TTS · voice " + ((state.brief && state.brief.voice) || "Kore") + (state.mode === "sample" ? " · replayed from a recorded run" : " · generated just now");
    } else {
      audio.removeAttribute("src");
      $("briefMeta").textContent = "Audio voice unavailable — press play to hear it with your device voice.";
    }
    $("briefProgress").style.width = "0%";
    setPlayIcon(false);

    // sentences
    const byId = {};
    state.cards.forEach((c) => { byId[c.id] = c; });
    $("briefSentences").innerHTML = (script.sentences || []).map((s, i) => {
      const c = s.card_id ? byId[s.card_id] : null;
      const cls = c ? c.status : "none";
      return '<button type="button" class="sentence" data-card="' + esc(s.card_id || "") + '" data-i="' + i + '"><span class="dot ' + esc(cls) + '"></span><span class="txt">' + esc(s.text) + "</span></button>";
    }).join("");
    $("briefSentences").querySelectorAll(".sentence").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cid = btn.dataset.card;
        if (cid) selectCard(cid, btn);
      });
    });

    // compact cards
    $("receiveCards").innerHTML = state.cards.map((c) => cardHtml(c, { selectable: true })).join("");
    bindCardClicks($("receiveCards"));
    $("quotePanel").hidden = true;
    state.selectedCardId = null;
  }

  function bindCardClicks(root) {
    root.querySelectorAll("[data-card]").forEach((el) => {
      el.addEventListener("click", () => selectCard(el.dataset.card));
      el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); selectCard(el.dataset.card); } });
    });
  }

  function selectCard(cardId, sentenceBtn) {
    const card = state.cards.find((c) => c.id === cardId);
    if (!card) return;
    state.selectedCardId = cardId;
    $("receiveCards").querySelectorAll(".baton-card").forEach((el) => el.classList.toggle("selected", el.dataset.card === cardId));
    $("briefSentences").querySelectorAll(".sentence").forEach((el) => el.classList.toggle("selected", el === sentenceBtn || el.dataset.card === cardId));
    $("quoteText").textContent = card.quote;
    $("quoteMeta").textContent = (card.equipment || "Equipment") + " · " + (card.symptom || "") + " · verbatim from the transcript";
    $("quotePanel").hidden = false;
    $("quotePanel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function speakQuote() {
    const card = state.cards.find((c) => c.id === state.selectedCardId);
    if (!card || !window.speechSynthesis) { toast("This browser has no speech synthesis."); return; }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(card.quote);
    u.lang = /[가-힣]/.test(card.quote) ? "ko-KR" : "en-US";
    u.rate = 0.95;
    window.speechSynthesis.speak(u);
  }

  function setPlayIcon(playing) {
    $("briefPlayIcon").innerHTML = playing
      ? '<path d="M6 5h4v14H6zM14 5h4v14h-4z" fill="currentColor"/>'
      : '<path d="M8 5v14l11-7z" fill="currentColor"/>';
  }

  function setupBriefAudio() {
    const audio = $("briefAudio");
    audio.addEventListener("play", () => setPlayIcon(true));
    audio.addEventListener("pause", () => setPlayIcon(false));
    audio.addEventListener("ended", () => { setPlayIcon(false); $("briefProgress").style.width = "0%"; });
    audio.addEventListener("timeupdate", () => {
      if (audio.duration && isFinite(audio.duration)) $("briefProgress").style.width = Math.min(100, (audio.currentTime / audio.duration) * 100) + "%";
    });
  }

  function toggleBrief() {
    const audio = $("briefAudio");
    if (audio.getAttribute("src")) {
      if (audio.paused) audio.play().catch(() => toast("Tap play once more to start the audio."));
      else audio.pause();
      return;
    }
    // device-voice fallback
    const script = (state.brief && state.brief.script) || { sentences: [] };
    if (!window.speechSynthesis) { toast("No audio available."); return; }
    window.speechSynthesis.cancel();
    (script.sentences || []).forEach((s) => {
      const u = new SpeechSynthesisUtterance(s.text);
      u.lang = /[가-힣]/.test(s.text) ? "ko-KR" : "en-US";
      window.speechSynthesis.speak(u);
    });
    setPlayIcon(true);
  }

  // ---------- STEP 4: QUIZ ----------

  function toQuiz() {
    if (!state.quiz) { toast("No read-back quiz for this handover."); return; }
    renderQuiz();
    setStep("quiz");
    showPanel("stepQuiz");
  }

  function renderQuiz() {
    const q = state.quiz;
    $("quizQuestion").textContent = q.question;
    const opts = $("quizOptions");
    opts.innerHTML = q.options.map((o, i) =>
      '<button type="button" class="quiz-option" data-i="' + i + '"><span class="letter">' + "ABC"[i] + '</span><span>' + esc(o.text) + "</span></button>"
    ).join("");
    opts.querySelectorAll(".quiz-option").forEach((btn) => {
      btn.addEventListener("click", () => gradeSelection(parseInt(btn.dataset.i, 10)));
    });
    $("quizResult").hidden = true;
    $("quizResult").innerHTML = "";
    $("quizRetry").hidden = true;
    $("quizBack").hidden = false;
    state.quizSelected = null;
    startQuizTimer();
  }

  function startQuizTimer() {
    clearInterval(state.quizTimer);
    const ring = $("quizTimer");
    const label = ring.querySelector("span");
    let left = 10.0;
    ring.style.setProperty("--pct", "100%");
    label.textContent = "10";
    state.quizTimer = setInterval(() => {
      left -= 0.1;
      if (left <= 0) {
        left = 0;
        clearInterval(state.quizTimer);
      }
      ring.style.setProperty("--pct", (left * 10) + "%");
      label.textContent = String(Math.ceil(left));
    }, 100);
  }

  async function gradeSelection(index) {
    if (state.quizSelected !== null) return;
    state.quizSelected = index;
    clearInterval(state.quizTimer);
    const opts = $("quizOptions");
    opts.querySelectorAll(".quiz-option").forEach((b) => { b.disabled = true; });
    const res = $("quizResult");
    res.hidden = false;
    res.className = "quiz-result";
    res.innerHTML = '<div class="qr-title">Grading with Gemini Decision 2…</div><div class="qr-feedback">Reading the card evidence against your answer.</div>';
    $("quizBack").hidden = true;
    try {
      const body = state.mode === "sample"
        ? { source: "sample", id: state.sampleId, selected_index: index }
        : { source: "session", id: state.sessionId, ticket: state.quizTicket || null, selected_index: index };
      const g = await api("/api/quiz/grade", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const btn = opts.querySelector('.quiz-option[data-i="' + index + '"]');
      const meta = "graded live by " + g.grader + (g.latency_ms ? " · " + g.latency_ms + " ms" : "") + (g.confidence != null ? " · confidence " + Number(g.confidence).toFixed(2) : "") + (g.grader_agreement === false ? " · key check applied" : "");
      if (g.correct) {
        if (btn) btn.classList.add("correct");
        res.className = "quiz-result ok";
        res.innerHTML = '<div class="qr-title">Understood ✓</div><div class="qr-feedback">' + esc(g.feedback) + "</div>"
          + (g.evidence_quote ? '<div class="qr-quote">“' + esc(g.evidence_quote) + "”</div>" : "")
          + '<div class="qr-meta">' + esc(meta) + "</div>"
          + '<div style="margin-top:14px"><button type="button" class="btn btn-amber" id="quizSignBtn">Sign the baton ✓</button></div>';
        $("quizSignBtn").addEventListener("click", () => signBaton(g, meta));
      } else {
        if (btn) btn.classList.add("wrong");
        res.className = "quiz-result bad";
        res.innerHTML = '<div class="qr-title">Not yet — go back to the card.</div><div class="qr-feedback">' + esc(g.feedback) + "</div>"
          + (g.evidence_quote ? '<div class="qr-quote"><b>' + esc(g.evidence_equipment || "Card") + "</b> — “" + esc(g.evidence_quote) + "”</div>" : "")
          + '<div class="qr-meta">' + esc(meta) + "</div>";
        $("quizRetry").hidden = false;
      }
    } catch (e) {
      res.className = "quiz-result bad";
      res.innerHTML = '<div class="qr-title">Could not grade that.</div><div class="qr-feedback">' + esc(e.message) + "</div>";
      $("quizRetry").hidden = false;
    }
  }

  function retryQuiz() {
    renderQuiz();
  }

  function signBaton(g, meta) {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0"), mm = String(now.getMinutes()).padStart(2, "0");
    const alerts = (state.recurrence && state.recurrence.alerts) || [];
    const chips = [
      '<span class="chip chip-closed">✓ ' + state.cards.length + " card" + (state.cards.length === 1 ? "" : "s") + " signed</span>",
      '<span class="chip chip-open">Read-back passed</span>',
    ];
    if (alerts.length) chips.push('<span class="chip chip-alert">↻ ' + alerts[0].shifts_in_row + "th shift in a row · " + esc(alerts[0].equipment) + "</span>");
    chips.push('<span class="chip">' + esc(g.grader) + "</span>");
    $("signedTitle").textContent = "Day shift → Night shift";
    $("signedTime").textContent = "Signed at " + hh + ":" + mm + " · " + (state.mode === "sample" ? "recorded shift replay" : "live handover") + " · no login, timestamped on this device";
    $("signedSummary").innerHTML = chips.join("");
    setStep("quiz");
    document.querySelectorAll(".stepper .step").forEach((el) => { el.classList.add("done"); el.classList.remove("active"); });
    showPanel("stepSigned");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------- RESET ----------

  function resetRitual() {
    clearInterval(state.quizTimer);
    if (state.audioUrl && String(state.audioUrl).startsWith("blob:")) {
      try { URL.revokeObjectURL(state.audioUrl); } catch (_) { /* ignore */ }
    }
    state.mode = null;
    state.sampleId = null;
    state.sessionId = null;
    state.sample = null;
    state.transcript = "";
    state.cards = [];
    state.dropped = [];
    state.contradictions = [];
    state.questions = [];
    state.answers = {};
    state.applied = [];
    state.cardsAfter = null;
    state.recurrence = { alerts: [] };
    state.brief = null;
    state.quiz = null;
    state.quizTicket = null;
    state.briefAudioUrl = null;
    state.audioUrl = null;
    state.meta = {};
    state.interviewSent = false;
    state.selectedCardId = null;
    state.quizSelected = null;
    const audio = $("briefAudio");
    try { audio.pause(); } catch (_) { /* ignore */ }
    audio.removeAttribute("src");
  }

  function resetToHome() {
    cancelRecording();
    resetRitual();
    setNote("");
    showView("home");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------- WIRING ----------

  function wire() {
    $("passBtn").addEventListener("click", startRecording);
    $("recStop").addEventListener("click", stopRecording);
    $("recCancel").addEventListener("click", cancelRecording);
    $("fileInput").addEventListener("change", (ev) => {
      const f = ev.target.files && ev.target.files[0];
      ev.target.value = "";
      if (!f) return;
      if (!f.type.startsWith("audio/") && !/\.(mp3|wav|m4a|webm|ogg|aac|flac)$/i.test(f.name)) {
        toast("Please choose an audio file.");
        return;
      }
      if (f.size > 4 * 1024 * 1024) { toast("That file is over 4 MB. Keep it under about 90 seconds."); return; }
      processAudio(f, f.name);
    });

    $("brandHome").addEventListener("click", (ev) => { ev.preventDefault(); resetToHome(); });
    $("cardsBack").addEventListener("click", resetToHome);
    $("transcriptToggle").addEventListener("click", () => {
      const body = $("transcriptBody");
      const open = body.hidden;
      body.hidden = !open;
      $("transcriptToggle").setAttribute("aria-expanded", String(open));
    });
    $("attachBtn").addEventListener("click", attachAnswers);
    $("toReceiveBtn").addEventListener("click", toReceive);
    $("receiveBack").addEventListener("click", () => { showPanel("stepCards"); setStep("cards"); });
    $("toQuizBtn").addEventListener("click", toQuiz);
    $("quizBack").addEventListener("click", () => { renderReceive(); setStep("receive"); showPanel("stepReceive"); });
    $("quizRetry").addEventListener("click", retryQuiz);
    $("briefPlay").addEventListener("click", toggleBrief);
    $("quoteSpeak").addEventListener("click", speakQuote);
    $("againBtn").addEventListener("click", () => { resetToHome(); });
    $("homeBtn").addEventListener("click", () => { resetToHome(); });
    setupBriefAudio();
  }

  document.addEventListener("DOMContentLoaded", () => {
    wire();
    initHome();
  });
})();

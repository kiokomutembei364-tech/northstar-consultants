/* Northstar Phase 10 dashboard voice: explicit push-to-talk; no paid provider. */
(function () {
  "use strict";

  var recognitionSupported =
    typeof window !== "undefined" &&
    (window.SpeechRecognition || window.webkitSpeechRecognition);
  var synthesisSupported =
    typeof window !== "undefined" && "speechSynthesis" in window;

  var recognition = null;
  var listening = false;

  function byId(id) { return document.getElementById(id); }

  function setStatus(message) {
    var el = byId("northstar-voice-status");
    if (el) el.textContent = message;
  }

  function setResponse(message) {
    var el = byId("northstar-voice-response");
    if (el) el.textContent = message;
  }

  function speak(text) {
    var speakBox = byId("northstar-voice-speak");
    if (!synthesisSupported || !speakBox || !speakBox.checked || !text) return;
    try {
      window.speechSynthesis.cancel();
      var utterance = new window.SpeechSynthesisUtterance(String(text));
      utterance.rate = 1.0;
      utterance.pitch = 1.0;
      window.speechSynthesis.speak(utterance);
    } catch (_) {
      setStatus("Spoken output unavailable; read the text response instead.");
    }
  }

  function stopSpeaking() {
    if (synthesisSupported) window.speechSynthesis.cancel();
  }

  function startListening() {
    var transcript = byId("northstar-voice-transcript");
    if (!transcript) return;
    if (!recognitionSupported) {
      setStatus("Voice recognition isn't supported in this browser. Type your message; text still works.");
      transcript.focus();
      return;
    }
    if (listening && recognition) {
      recognition.stop();
      return;
    }
    var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    recognition = new Recognition();
    recognition.lang = navigator.language || "en-US";
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onstart = function () {
      listening = true;
      setStatus("Listening… release / stop when finished. Review transcript before sending.");
    };
    recognition.onresult = function (event) {
      var transcriptText = "";
      for (var i = event.resultIndex; i < event.results.length; i++) {
        if (event.results[i].isFinal) transcriptText += event.results[i][0].transcript;
      }
      if (transcriptText.trim()) transcript.value = transcriptText.trim();
      setStatus("Review or edit transcript, then Send.");
    };
    recognition.onerror = function (event) {
      listening = false;
      setStatus("Voice input unavailable (" + (event.error || "error") + "). Type instead.");
    };
    recognition.onend = function () {
      listening = false;
      if (transcript.value.trim()) setStatus("Review transcript, then Send.");
      else setStatus("No speech captured. Type instead.");
    };
    try { recognition.start(); } catch (_) { listening = false; setStatus("Voice input could not start. Type instead."); }
  }

  function cancelVoiceInput() {
    if (recognition && listening) recognition.abort();
    listening = false;
    var transcript = byId("northstar-voice-transcript");
    if (transcript) transcript.value = "";
    setStatus("Voice input cancelled.");
  }

  async function sendReviewedMessage() {
    var transcript = byId("northstar-voice-transcript");
    if (!transcript) return;
    var message = transcript.value.trim();
    if (!message) { setStatus("Enter or speak a message first."); return; }
    var send = byId("northstar-voice-send");
    if (send) send.disabled = true;
    setStatus("Checking verified read-only information…");
    try {
      var response = await fetch("/api/voice/dashboard", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify({ message: message.slice(0, 1500) })
      });
      var json = {};
      try { json = await response.json(); } catch (_) {}
      if (response.ok) {
        var reply = json.reply || "No verified answer.";
        setResponse(reply);
        transcript.value = "";
        setStatus(json.external_action_taken ? "Unexpected external action flag; inspect server." : "No external action taken.");
        speak(reply);
      } else {
        var error = typeof json.detail === "string" ? json.detail : "Voice query failed. Use text chat or try again.";
        setResponse(error);
        setStatus("No external action taken.");
      }
    } catch (_) {
      setResponse("Could not reach the voice service. Type your question or use chat. No external action taken.");
      setStatus("Connection error.");
    } finally { if (send) send.disabled = false; }
  }

  function init() {
    var listen = byId("northstar-voice-listen");
    var send = byId("northstar-voice-send");
    var cancel = byId("northstar-voice-cancel");
    var stopSpeakingBtn = byId("northstar-voice-stop-speaking");
    if (listen) listen.addEventListener("click", startListening);
    if (send) send.addEventListener("click", sendReviewedMessage);
    if (cancel) cancel.addEventListener("click", cancelVoiceInput);
    if (stopSpeakingBtn) stopSpeakingBtn.addEventListener("click", stopSpeaking);
    if (!recognitionSupported) setStatus("Voice recognition unavailable; text input remains available.");
    else setStatus("Voice ready. Push to talk; review transcript before sending.");
  }

  if (document.body) init(); else document.addEventListener("DOMContentLoaded", init);
})();

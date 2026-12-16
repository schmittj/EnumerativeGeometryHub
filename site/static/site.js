document.addEventListener("DOMContentLoaded", function () {
  if (window.renderMathInElement) {
    renderMathInElement(document.body, {delimiters: [
      {left: "$$", right: "$$", display: true}, {left: "$", right: "$", display: false},
      {left: "\\(", right: "\\)", display: false}], throwOnError: false,
      ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code"]});
  }
  var ai = document.getElementById("ai-only");
  if (ai) ai.addEventListener("click", function (e) {
    e.preventDefault();
    var on = ai.classList.toggle("on");
    document.querySelectorAll(".item").forEach(function (it) { it.classList.toggle("hidden", on && it.dataset.ai === "0"); });
    document.querySelectorAll("section.group").forEach(function (g) {
      g.style.display = on && !g.querySelector(".item:not(.hidden)") ? "none" : ""; });
  });
  // open the item named in the URL hash
  var t = location.hash && document.getElementById(location.hash.slice(1));
  if (t) { var d = t.querySelector("details"); if (d) d.open = true; }
});

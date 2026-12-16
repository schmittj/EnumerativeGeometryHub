document.addEventListener("DOMContentLoaded", function () {
  if (window.renderMathInElement) {
    renderMathInElement(document.body, {delimiters: [
      {left: "$$", right: "$$", display: true}, {left: "$", right: "$", display: false},
      {left: "\\(", right: "\\)", display: false}], throwOnError: false,
      ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code"]});
  }
  // open the item named in the URL hash
  var t = location.hash && document.getElementById(location.hash.slice(1));
  if (t) { var d = t.querySelector("details"); if (d) d.open = true; }
});

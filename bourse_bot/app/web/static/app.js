// Bouton « Copier » des tickets (aucune donnée n'est envoyée ailleurs).
document.addEventListener("click", function (e) {
  const b = e.target.closest(".copier");
  if (!b) return;
  const t = document.getElementById(b.dataset.cible).innerText;
  navigator.clipboard.writeText(t).then(function () { b.textContent = "✔ Copié"; });
});

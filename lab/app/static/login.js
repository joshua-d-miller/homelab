document.getElementById("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = document.getElementById("message");
  const box = document.getElementById("password");
  message.textContent = "";
  try {
    const r = await fetch("/api/login", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password: box.value})});
    if (r.ok) return location.reload();
    message.textContent = (await r.json()).error;
  } catch { message.textContent = "The page could not be reached."; }
  box.select();
});

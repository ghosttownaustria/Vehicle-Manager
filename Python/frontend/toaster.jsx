import { createRoot } from "react-dom/client";
import { Toaster, toast } from "sonner";

const root = document.createElement("div");
document.body.appendChild(root);
createRoot(root).render(<Toaster position="bottom-right" expand={false} pauseWhenPageIsHidden />);

// Offene Toasts überleben Seitenwechsel: sessionStorage hält Text und Ablaufzeit.
const KEY = "toasts";
const load = () => JSON.parse(sessionStorage.getItem(KEY) || "[]");
const save = list => sessionStorage.setItem(KEY, JSON.stringify(list));

// kind: success | danger | warning | info
const show = (message, kind = "info", duration) => {
    const type = kind === "danger" ? "error" : kind;
    duration ??= type === "success" || type === "info" ? 4000 : 7000;
    const id = `${Date.now()}-${Math.random()}`;
    const forget = () => save(load().filter(t => t.id !== id));
    save([...load(), { id, message, kind, until: Date.now() + duration }]);
    (toast[type] || toast)(message, { id, duration, onDismiss: forget, onAutoClose: forget });
};
window.toast = show;

const pending = load().filter(t => t.until > Date.now());
save([]);
pending.forEach(t => show(t.message, t.kind, t.until - Date.now()));
JSON.parse(document.getElementById("flashes")?.textContent || "[]").forEach(([kind, message]) => show(message, kind));

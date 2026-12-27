import { createRoot } from "react-dom/client";
import "../styles.css";
import "../theme";
import { ToastProvider } from "../components/ui";
import { CheckPage } from "./CheckPage";

// The fonts load now, not when a letter is first needed: the internet may be off by then.
for (const font of ["400", "500", "600"].map((w) => `${w} 14px "IBM Plex Sans"`).concat('400 14px "IBM Plex Mono"')) void document.fonts.load(font, "Aa₹ş–▸▾").catch(() => {});
createRoot(document.getElementById("root")!).render(<ToastProvider><CheckPage /></ToastProvider>);

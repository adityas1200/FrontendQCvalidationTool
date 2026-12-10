import { createRoot } from "react-dom/client";
import { installRtbSupabaseGuard } from "@/lib/rtbSupabaseGuard";
import App from "./App.tsx";
import "./index.css";

installRtbSupabaseGuard();

createRoot(document.getElementById("root")!).render(<App />);

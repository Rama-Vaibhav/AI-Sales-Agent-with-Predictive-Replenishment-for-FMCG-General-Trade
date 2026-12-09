import { useEffect, useState } from "react";

/** Browsers load speech-synthesis voices asynchronously: re-render when the list arrives or changes. */
export function useVoicesVersion(): number {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const bump = () => setVersion((v) => v + 1);
    window.speechSynthesis.addEventListener("voiceschanged", bump);
    window.speechSynthesis.getVoices();
    return () => window.speechSynthesis.removeEventListener("voiceschanged", bump);
  }, []);
  return version;
}

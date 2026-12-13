import { useEffect, useState } from "react";

/** Crisp SVG QR code, generated in the browser (qrcode library is lazy-loaded). */
export function Qr({ value, className }: { value: string; className?: string }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let alive = true;
    if (!value) return;
    import("qrcode").then((QR) =>
      QR.toString(value, { type: "svg", margin: 1, errorCorrectionLevel: "M", color: { dark: "#0B1F17", light: "#FFFFFF" } }).then(
        (s) => alive && setSvg(s),
      ),
    );
    return () => {
      alive = false;
    };
  }, [value]);
  return <div className={className} role="img" aria-label={`QR code for ${value}`} dangerouslySetInnerHTML={{ __html: svg }} />;
}

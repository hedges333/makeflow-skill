// Positive fixture: intentionally triggers React framework Semgrep rules.
import React, { useEffect, useRef } from "react";

export function UnsafeHtmlWidget({ rawHtml }: { rawHtml: string }) {
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(async () => {
    const res = await fetch("/api/profile");
    const html = await res.text();
    if (boxRef.current) {
      boxRef.current.innerHTML = html;
    }
  }, []);

  return <div ref={boxRef} dangerouslySetInnerHTML={{ __html: rawHtml }} />;
}

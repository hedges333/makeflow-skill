// Negative fixture: clean React patterns triggering zero framework findings.
import React, { useEffect, useRef, useState } from "react";
import DOMPurify from "dompurify";

export function SafeHtmlWidget({ rawHtml }: { rawHtml: string }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [content, setContent] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    async function loadProfile() {
      const res = await fetch("/api/profile", { signal: controller.signal });
      const text = await res.text();
      setContent(text);
      if (boxRef.current) {
        boxRef.current.innerHTML = DOMPurify.sanitize(text);
      }
    }
    void loadProfile();
    return () => controller.abort();
  }, []);

  return (
    <section>
      <p>{content}</p>
      <div
        ref={boxRef}
        dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(rawHtml) }}
      />
    </section>
  );
}

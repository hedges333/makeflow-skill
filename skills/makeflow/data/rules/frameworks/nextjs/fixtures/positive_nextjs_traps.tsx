// Positive fixture: intentionally triggers Next.js framework Semgrep rules.
import { notFound, redirect } from "next/navigation";

export const unsafeNextConfig = {
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "**",
      },
    ],
  },
};

export async function unsafeServerAction(userId: string) {
  try {
    const ok = await saveRecord(userId);
    if (!ok) {
      notFound();
    }
    redirect("/dashboard");
  } catch (err) {
    console.error("Swallowed navigation signal", err);
    return { error: "failed" };
  }
}

async function saveRecord(userId: string): Promise<boolean> {
  return Boolean(userId);
}

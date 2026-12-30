// Negative fixture: clean Next.js patterns triggering zero framework findings.
import { notFound, redirect, unstable_rethrow } from "next/navigation";

export const safeNextConfig = {
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "cdn.example.com",
        pathname: "/media/**",
      },
    ],
  },
};

export async function safeServerActionOutsideTry(userId: string) {
  let ok = false;
  try {
    ok = await saveRecord(userId);
  } catch (err) {
    console.error("Save failed", err);
    return { error: "failed" };
  }
  if (!ok) {
    notFound();
  }
  redirect("/dashboard");
}

export async function safeServerActionWithRethrow(userId: string) {
  try {
    const ok = await saveRecord(userId);
    if (!ok) {
      notFound();
    }
    redirect("/dashboard");
  } catch (err) {
    unstable_rethrow(err);
    console.error("Save failed", err);
    return { error: "failed" };
  }
}

async function saveRecord(userId: string): Promise<boolean> {
  return Boolean(userId);
}

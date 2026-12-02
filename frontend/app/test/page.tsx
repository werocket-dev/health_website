"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { setScope } from "@/lib/scope";

// Ancienne page Test : on bascule le sélecteur sur « Test » puis on ouvre le tableau de bord.
export default function TestPage() {
  const router = useRouter();
  useEffect(() => {
    setScope("test");
    router.replace("/");
  }, [router]);
  return null;
}

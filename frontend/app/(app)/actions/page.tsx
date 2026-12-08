"use client";

import { useScope } from "@/lib/scope";
import { ActionsView } from "./ActionsView";

export default function ActionsPage() {
  const scope = useScope();
  return <ActionsView key={scope} scope={scope} />;
}

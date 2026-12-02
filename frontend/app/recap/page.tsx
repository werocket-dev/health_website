import { redirect } from "next/navigation";

// Ancienne adresse du récap : il est devenu le tableau de bord.
export default function RecapPage() {
  redirect("/");
}

"use client";

import { useState } from "react";
import { Button } from "@heroui/react";

export function ThemeToggle() {
  const [dark, setDark] = useState(false);

  function toggleTheme() {
    const nextDark = !dark;
    document.documentElement.dataset.theme = nextDark ? "radiusdark" : "radiuslight";
    setDark(nextDark);
  }

  return (
    <Button
      isIconOnly
      size="sm"
      variant="tertiary"
      aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
      onPress={toggleTheme}
    >
      <span aria-hidden="true">{dark ? "☀" : "◐"}</span>
    </Button>
  );
}

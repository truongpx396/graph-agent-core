import { navRow, navWords } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { useTheme } from "./theme";

export function ThemeToggle() {
  const { theme, toggle } = useTheme();
  const next = theme === "dark" ? "Light theme" : "Dark theme";
  return (
    <button type="button" id="themeToggle" className={navRow} title={`Switch to the ${next.toLowerCase()}`} onClick={toggle}>
      <Icon name={theme === "dark" ? "sun" : "moon"} label="" className="size-4" />
      <span className={navWords}>{next}</span>
    </button>
  );
}

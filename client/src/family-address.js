export function familyAddress(kind, ...segments) {
  return ["hoard://prometheus", kind, ...segments.map(encodeURIComponent)].join("/");
}

export function fileAddress(kind, node, path, home) {
  if (path === home || path.startsWith(home + "/")) {
    return familyAddress(kind, node, "home", ...path.slice(home.length + 1).split("/").filter(Boolean));
  }
  return familyAddress(kind, node, "root", ...path.split("/").filter(Boolean));
}

export function filePath(addressPath) {
  const [base, ...parts] = (addressPath || "").split("/");
  if (!["home", "root"].includes(base) || parts.some((part) => ["", ".", ".."].includes(part))) return null;
  if (base === "root") return "/" + parts.join("/");
  return parts.length ? "~/" + parts.join("/") : "~";
}

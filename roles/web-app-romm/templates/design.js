(function () {
  const root = document.documentElement;
  function follow() {
    const theme = root.classList.contains("r-dark")
      ? "dark"
      : root.classList.contains("r-light")
        ? "light"
        : null;
    if (theme === null) {
      root.removeAttribute("data-design-theme");
    } else if (root.getAttribute("data-design-theme") !== theme) {
      root.setAttribute("data-design-theme", theme);
    }
  }
  follow();
  new MutationObserver(follow).observe(root, {
    attributes: true,
    attributeFilter: ["class"],
  });
})();

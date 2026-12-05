/* Yazdırma sayfası: "Yazdır / PDF" düğmesi tarayıcının yazdırma penceresini açar. */
document.addEventListener("DOMContentLoaded", function () {
  var button = document.querySelector("[data-print]");
  if (button) {
    button.addEventListener("click", function () {
      window.print();
    });
  }
});

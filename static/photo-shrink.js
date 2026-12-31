// Shrink large photos in the browser, because Vercel limits the upload size.
(function () {
  const input = document.getElementById('id_images');
  if (!input || !window.DataTransfer || !window.createImageBitmap) return;
  const button = input.form.querySelector('button[type="submit"]');

  async function shrink(file) {
    if (file.size <= 600 * 1024) return file;
    try {
      const image = await createImageBitmap(file, { imageOrientation: 'from-image' });
      const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(image.width * scale);
      canvas.height = Math.round(image.height * scale);
      const context = canvas.getContext('2d');
      context.fillStyle = '#fff';
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((done) => canvas.toBlob(done, 'image/jpeg', 0.82));
      if (!blob || blob.size >= file.size) return file;
      return new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' });
    } catch {
      return file;
    }
  }

  input.addEventListener('change', async () => {
    if (button) button.disabled = true;
    const list = new DataTransfer();
    for (const file of input.files) list.items.add(await shrink(file));
    input.files = list.files;
    const total = Array.from(input.files).reduce((sum, file) => sum + file.size, 0);
    input.setCustomValidity(total > 4 * 1024 * 1024 ? 'Photos are too large together. Choose fewer.' : '');
    input.reportValidity();
    if (button) button.disabled = false;
  });
})();

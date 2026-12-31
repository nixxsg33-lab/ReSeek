(() => {
  const form = document.querySelector('.profile-photo-form');
  const fileInput = form && form.querySelector('.profile-file-input');
  const dialog = document.getElementById('profile-crop-dialog');
  const canvas = document.getElementById('profile-crop-canvas');
  const zoomInput = document.getElementById('profile-crop-zoom');
  const saveButton = document.getElementById('profile-crop-save');
  const error = document.getElementById('profile-crop-error');
  const pageError = document.getElementById('profile-photo-error');

  if (!form || !fileInput || !dialog || !canvas || !zoomInput || !saveButton || !error || !pageError) {
    return;
  }

  const context = canvas.getContext('2d');
  const maximumUploadSize = 2 * 1024 * 1024;
  let image = null;
  let objectUrl = null;
  let rotation = 0;
  let offsetX = 0;
  let offsetY = 0;
  let activePointer = null;
  let pointerStart = null;
  let cropReady = false;

  function setError(message) {
    error.textContent = message;
    error.hidden = !message;
    pageError.textContent = message;
    pageError.hidden = !message;
  }

  function scaleFor(size) {
    const swapsDimensions = Math.abs(rotation % 180) === 90;
    const width = swapsDimensions ? image.height : image.width;
    const height = swapsDimensions ? image.width : image.height;
    return Math.max(size / width, size / height) * Number(zoomInput.value);
  }

  function clampOffset(size) {
    if (!image) {
      return;
    }
    const scale = scaleFor(size);
    const swapsDimensions = Math.abs(rotation % 180) === 90;
    const drawnWidth = (swapsDimensions ? image.height : image.width) * scale;
    const drawnHeight = (swapsDimensions ? image.width : image.height) * scale;
    offsetX = Math.max(-Math.max(0, (drawnWidth - size) / 2), Math.min(offsetX, Math.max(0, (drawnWidth - size) / 2)));
    offsetY = Math.max(-Math.max(0, (drawnHeight - size) / 2), Math.min(offsetY, Math.max(0, (drawnHeight - size) / 2)));
  }

  function draw(target, size) {
    if (!image) {
      return;
    }
    clampOffset(canvas.width);
    const ratio = size / canvas.width;
    const scale = scaleFor(size);
    target.clearRect(0, 0, size, size);
    target.save();
    target.translate(size / 2 + offsetX * ratio, size / 2 + offsetY * ratio);
    target.rotate((rotation * Math.PI) / 180);
    target.scale(scale, scale);
    target.drawImage(image, -image.width / 2, -image.height / 2);
    target.restore();
  }

  function renderPreview() {
    if (context && image) {
      draw(context, canvas.width);
    }
  }

  function closeDialog(clearSelection) {
    dialog.hidden = true;
    image = null;
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
    if (clearSelection) {
      fileInput.value = '';
      cropReady = false;
    }
  }

  function openDialog(file) {
    if (file.size > maximumUploadSize) {
      setError('Profile photos must be 2 MB or smaller.');
      fileInput.value = '';
      cropReady = false;
      return;
    }

    setError('');
    saveButton.disabled = false;
    image = new Image();
    objectUrl = URL.createObjectURL(file);
    image.onload = () => {
      rotation = 0;
      offsetX = 0;
      offsetY = 0;
      zoomInput.value = '1';
      dialog.hidden = false;
      renderPreview();
      document.getElementById('profile-crop-save').focus();
    };
    image.onerror = () => {
      setError('Choose a valid image file.');
      closeDialog(true);
    };
    image.src = objectUrl;
  }

  function finishCrop() {
    if (!image) {
      return;
    }
    setError('');
    const output = document.createElement('canvas');
    output.width = 512;
    output.height = 512;
    const outputContext = output.getContext('2d');
    if (!outputContext) {
      setError('Your browser could not crop this image.');
      return;
    }
    draw(outputContext, output.width);
    if (typeof File === 'undefined' || typeof DataTransfer === 'undefined') {
      setError('Your browser does not support uploading a cropped photo.');
      return;
    }

    const tryQuality = (quality) => {
      output.toBlob((blob) => {
        if (!blob) {
          setError('Your browser could not crop this image.');
          return;
        }
        if (blob.size > maximumUploadSize && quality > 0.55) {
          tryQuality(quality - 0.1);
          return;
        }
        if (blob.size > maximumUploadSize) {
          setError('The cropped photo is larger than 2 MB. Zoom out or choose another image.');
          return;
        }
        const croppedFile = new File([blob], 'profile-photo.jpg', {
          type: 'image/jpeg',
          lastModified: Date.now(),
        });
        const transfer = new DataTransfer();
        transfer.items.add(croppedFile);
        fileInput.files = transfer.files;
        cropReady = true;
        closeDialog(false);
      }, 'image/jpeg', quality);
    };

    tryQuality(0.9);
  }

  fileInput.addEventListener('change', () => {
    cropReady = false;
    const file = fileInput.files && fileInput.files[0];
    if (file) {
      openDialog(file);
    }
  });
  form.addEventListener('submit', (event) => {
    if (fileInput.files.length && !cropReady) {
      event.preventDefault();
      setError('Save the crop before uploading this photo.');
    }
  });

  zoomInput.addEventListener('input', renderPreview);
  document.querySelectorAll('[data-crop-cancel]').forEach((button) => {
    button.addEventListener('click', () => {
      closeDialog(true);
      setError('');
    });
  });
  saveButton.addEventListener('click', finishCrop);
  dialog.addEventListener('click', (event) => {
    if (event.target.classList.contains('profile-crop-dialog')) {
      closeDialog(true);
      setError('');
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !dialog.hidden) {
      closeDialog(true);
      setError('');
    }
  });

  document.getElementById('profile-crop-rotate').addEventListener('click', () => {
    rotation = (rotation + 90) % 360;
    renderPreview();
  });
  canvas.addEventListener('pointerdown', (event) => {
    if (!image) {
      return;
    }
    activePointer = event.pointerId;
    pointerStart = {
      x: event.clientX,
      y: event.clientY,
      offsetX,
      offsetY,
    };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove', (event) => {
    if (event.pointerId !== activePointer || !pointerStart) {
      return;
    }
    const bounds = canvas.getBoundingClientRect();
    offsetX = pointerStart.offsetX
      + (event.clientX - pointerStart.x) * canvas.width / bounds.width;
    offsetY = pointerStart.offsetY
      + (event.clientY - pointerStart.y) * canvas.height / bounds.height;
    renderPreview();
  });
  const stopDragging = (event) => {
    if (event.pointerId === activePointer) {
      activePointer = null;
      pointerStart = null;
    }
  };
  canvas.addEventListener('pointerup', stopDragging);
  canvas.addEventListener('pointercancel', stopDragging);
})();

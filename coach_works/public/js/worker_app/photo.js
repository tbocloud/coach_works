// A camera photo made small on the phone before it is kept and sent:
// at most 1280 px on its long side, JPEG quality 0.7. Drawing on a canvas also drops EXIF (GPS).
export const MAX_SIDE = 1280;
export const QUALITY = 0.7;

function loadImage(file) {
	return new Promise((resolve, reject) => {
		const url = URL.createObjectURL(file);
		const image = new Image();
		image.onload = () => {
			URL.revokeObjectURL(url);
			resolve(image);
		};
		image.onerror = () => {
			URL.revokeObjectURL(url);
			reject(new Error("not an image"));
		};
		image.src = url;
	});
}

export function fitSize(width, height, max = MAX_SIDE) {
	const scale = Math.min(1, max / Math.max(width, height));
	return { width: Math.round(width * scale), height: Math.round(height * scale) };
}

export async function resizePhoto(file) {
	// the browser turns the picture upright (EXIF orientation) when it draws an <img>
	const image = await loadImage(file);
	const size = fitSize(image.naturalWidth, image.naturalHeight);
	const canvas = document.createElement("canvas");
	canvas.width = size.width;
	canvas.height = size.height;
	const context = canvas.getContext("2d");
	context.fillStyle = "#fff";
	context.fillRect(0, 0, size.width, size.height);
	context.drawImage(image, 0, 0, size.width, size.height);
	const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", QUALITY));
	canvas.width = canvas.height = 0;
	if (!blob) throw new Error("could not make the photo");
	return blob;
}

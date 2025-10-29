import argparse
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from pathlib import Path
from typing import Iterable, Tuple, Optional

from PIL import Image

try:
    from PIL.Image import Resampling
    LANCZOS = Resampling.LANCZOS
except ImportError:
    # Fallback for older Pillow versions
    LANCZOS = Image.LANCZOS


WATERMARK_WIDTH_RATIO = 0.70  # 70% of resized image width
WATERMARK_OPACITY = 0.20  # 20% opacity
# Watermark in root folder relative to script location
DEFAULT_WATERMARK_PATH = Path(__file__).parent / "LOGO.png"


def iter_images(input_dir: Path) -> Iterable[Path]:
    exts = {".jpg", ".jpeg", ".JPG", ".JPEG", ".arw", ".ARW"}
    for p in sorted(input_dir.iterdir()):
        if not p.is_file():
            continue
        if p.suffix in exts:
            # Skip files that already have -wm suffix
            stem = p.stem
            if stem.endswith("-wm"):
                continue
            yield p


def compute_resize_dimensions(original_size: Tuple[int, int], max_width: int) -> Tuple[int, int]:
    width, height = original_size
    if width <= max_width:
        return width, height
    # Maintain aspect ratio - resize based on max width
    new_height = max(1, round(height * (max_width / width)))
    return max_width, new_height


def load_and_scale_watermark(watermark_path: Path, target_width: int) -> Image.Image:
    wm = Image.open(watermark_path).convert("RGBA")
    w_w, w_h = wm.size
    if w_w == target_width:
        return wm
    # Keep aspect ratio by scaling height accordingly
    new_height = max(1, round(w_h * (target_width / w_w)))
    return wm.resize((target_width, new_height), LANCZOS)


def place_center(base_size: Tuple[int, int], overlay_size: Tuple[int, int]) -> Tuple[int, int]:
    base_w, base_h = base_size
    over_w, over_h = overlay_size
    # Center watermark both horizontally and vertically
    left = max(0, (base_w - over_w) // 2)
    top = max(0, (base_h - over_h) // 2)
    return left, top


def _open_image_rgb(image_path: Path, apply_gamma: bool = True) -> Image.Image:
    """Open an image and return a PIL Image in RGB mode.
    Supports JPEG via Pillow and ARW via rawpy if available.
    
    Args:
        image_path: Path to the image file
        apply_gamma: If True and file is ARW, apply 2.2 gamma correction for better contrast
    """
    suffix = image_path.suffix.lower()
    if suffix == ".arw":
        try:
            import rawpy  # type: ignore
            import numpy as np  # type: ignore
        except Exception as exc:
            raise RuntimeError(
                "ARW support requires 'rawpy' and 'numpy' to be installed."
            ) from exc
        with rawpy.imread(str(image_path)) as raw:
            rgb = raw.postprocess(no_auto_bright=True, output_bps=8)
        
        # Apply 2.2 gamma correction for better contrast (linear to sRGB)
        if apply_gamma:
            gamma = 2.2
            # Normalize to 0-1, apply gamma encoding, then scale back to 0-255
            rgb_normalized = rgb.astype(np.float32) / 255.0
            rgb_gamma = np.power(rgb_normalized, 1.0 / gamma)
            rgb = (rgb_gamma * 255.0).clip(0, 255).astype(np.uint8)
        
        return Image.fromarray(rgb, mode="RGB")
    # Fallback to Pillow for standard formats
    with Image.open(image_path) as im:
        return im.convert("RGB")


def process_image(
    image_path: Path,
    max_width: int,
    watermark_enabled: bool,
    watermark_path: Optional[Path],
    output_dir: Path,
    output_suffix: str,
    jpeg_quality: int,
) -> Path:
    im = _open_image_rgb(image_path)
    new_w, new_h = compute_resize_dimensions(im.size, max_width)
    if (new_w, new_h) != im.size:
        im = im.resize((new_w, new_h), LANCZOS)

    # Apply watermark if enabled
    if watermark_enabled and watermark_path and watermark_path.exists():
        # Prepare watermark scaled to 70% of image width
        wm_target_width = max(1, int(round(new_w * WATERMARK_WIDTH_RATIO)))
        wm = load_and_scale_watermark(watermark_path, wm_target_width)
        
        # Apply opacity (20%)
        if wm.mode == "RGBA":
            # Create a new alpha channel with reduced opacity
            alpha = wm.split()[3]
            alpha = alpha.point(lambda x: int(x * WATERMARK_OPACITY))
            wm.putalpha(alpha)

        # Composite watermark (centered)
        position = place_center((new_w, new_h), wm.size)
        base_rgba = im.convert("RGBA")
        base_rgba.alpha_composite(wm, dest=position)
        result = base_rgba.convert("RGB")  # back to RGB for JPEG
    else:
        result = im

    # Determine output path
    if output_dir:
        out_path = output_dir / f"{image_path.stem}{output_suffix}.jpg"
    else:
        out_path = image_path.with_name(f"{image_path.stem}{output_suffix}.jpg")
    
    result.save(
        out_path,
        format="JPEG",
        quality=jpeg_quality,
        optimize=True,
        subsampling="4:2:0",
        progressive=True,
    )
    return out_path


def run(
    input_dir: Path,
    max_width: int,
    watermark_enabled: bool,
    watermark_path: Optional[Path],
    output_dir: Optional[Path],
    output_suffix: str,
    jpeg_quality: int,
    process_first_only: bool,
    status_callback=None,
) -> Tuple[int, int]:
    """
    Process images from input directory.
    Returns (processed_count, error_count).
    """
    if not input_dir.exists() or not input_dir.is_dir():
        if status_callback:
            status_callback(f"ERROR: Input directory not found: {input_dir}\n")
        raise ValueError(f"Input directory not found: {input_dir}")
    
    if watermark_enabled:
        if not watermark_path or not watermark_path.exists():
            if status_callback:
                status_callback(f"ERROR: Watermark file not found: {watermark_path}\n")
            raise ValueError(f"Watermark file not found: {watermark_path}")

    images = list(iter_images(input_dir))
    if not images:
        if status_callback:
            status_callback("No matching images found.\n")
        return 0, 0

    # Ensure output directory exists if specified
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)

    if status_callback:
        status_callback(f"Found {len(images)} image(s) to process.\n")
        if process_first_only:
            status_callback("Processing first image only...\n")
        else:
            status_callback("Processing all images...\n")

    processed = 0
    errors = 0
    images_to_process = images[:1] if process_first_only else images
    
    for p in images_to_process:
        try:
            out = process_image(
                p,
                max_width,
                watermark_enabled,
                watermark_path,
                output_dir,
                output_suffix,
                jpeg_quality,
            )
            msg = f"Processed: {p.name} -> {out.name}\n"
            if status_callback:
                status_callback(msg)
            processed += 1
        except Exception as exc:
            msg = f"ERROR processing {p.name}: {exc}\n"
            if status_callback:
                status_callback(msg)
            errors += 1
    
    summary = f"\nDone. Processed {processed} image(s), {errors} error(s).\n"
    if status_callback:
        status_callback(summary)
    return processed, errors


class WatermarkerGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Image Watermarker")
        self.root.geometry("600x650")
        
        # Variables
        self.input_dir = tk.StringVar()
        self.max_width = tk.StringVar(value="960")
        self.watermark_enabled = tk.BooleanVar(value=True)
        self.output_dir = tk.StringVar()
        self.output_suffix = tk.StringVar(value="-wm")
        self.quality = tk.IntVar(value=3)
        self.process_first_only = tk.BooleanVar(value=False)
        
        self.setup_ui()
    
    def setup_ui(self):
        # Main container
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        
        row = 0
        
        # Input folder selection
        ttk.Label(main_frame, text="Input Folder:").grid(row=row, column=0, sticky=tk.W, pady=5)
        ttk.Entry(main_frame, textvariable=self.input_dir, state="readonly", width=50).grid(
            row=row, column=1, sticky=(tk.W, tk.E), padx=5, pady=5
        )
        ttk.Button(main_frame, text="Browse...", command=self.select_input_folder).grid(
            row=row, column=2, padx=5, pady=5
        )
        row += 1
        
        # Resolution selection
        ttk.Label(main_frame, text="Max Width:").grid(row=row, column=0, sticky=tk.W, pady=5)
        resolution_combo = ttk.Combobox(
            main_frame,
            textvariable=self.max_width,
            values=["720", "768", "800", "960", "1024", "1080", "1280", "1600", "1920", "2048"],
            state="readonly",
            width=15
        )
        resolution_combo.grid(row=row, column=1, sticky=tk.W, padx=5, pady=5)
        row += 1
        
        # Watermark toggle
        ttk.Checkbutton(
            main_frame,
            text="Enable Watermark",
            variable=self.watermark_enabled
        ).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=5)
        row += 1
        
        # Output folder selection
        ttk.Label(main_frame, text="Output Folder:").grid(row=row, column=0, sticky=tk.W, pady=5)
        ttk.Entry(main_frame, textvariable=self.output_dir, state="readonly", width=50).grid(
            row=row, column=1, sticky=(tk.W, tk.E), padx=5, pady=5
        )
        ttk.Button(main_frame, text="Browse...", command=self.select_output_folder).grid(
            row=row, column=2, padx=5, pady=5
        )
        row += 1
        
        # Output suffix
        ttk.Label(main_frame, text="Output Suffix:").grid(row=row, column=0, sticky=tk.W, pady=5)
        ttk.Entry(main_frame, textvariable=self.output_suffix, width=20).grid(
            row=row, column=1, sticky=tk.W, padx=5, pady=5
        )
        row += 1
        
        # JPEG Quality
        quality_frame = ttk.Frame(main_frame)
        quality_frame.grid(row=row, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=5)
        ttk.Label(quality_frame, text="JPEG Quality:").grid(row=0, column=0, sticky=tk.W, padx=(0, 10))
        quality_scale = ttk.Scale(
            quality_frame,
            from_=1,
            to=10,
            variable=self.quality,
            orient=tk.HORIZONTAL,
            length=200
        )
        quality_scale.grid(row=0, column=1, padx=5)
        self.quality_label = ttk.Label(quality_frame, text="3")
        self.quality_label.grid(row=0, column=2, padx=5)
        quality_scale.configure(command=self.update_quality_label)
        row += 1
        
        # Process first image only
        ttk.Checkbutton(
            main_frame,
            text="Process First Image Only",
            variable=self.process_first_only
        ).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=5)
        row += 1
        
        # Start button
        start_button = ttk.Button(
            main_frame,
            text="Start Processing",
            command=self.start_processing
        )
        start_button.grid(row=row, column=0, columnspan=3, pady=10)
        row += 1
        
        # Status area
        ttk.Label(main_frame, text="Status:").grid(row=row, column=0, sticky=(tk.W, tk.N), pady=5)
        self.status_text = scrolledtext.ScrolledText(
            main_frame,
            height=10,
            width=60,
            wrap=tk.WORD,
            state=tk.DISABLED
        )
        self.status_text.grid(row=row, column=1, columnspan=2, sticky=(tk.W, tk.E), padx=5, pady=5)
        row += 1
    
    def update_quality_label(self, value):
        """Update quality label when slider changes."""
        self.quality_label.config(text=str(int(float(value))))
    
    def select_input_folder(self):
        folder = filedialog.askdirectory(title="Select Input Folder")
        if folder:
            self.input_dir.set(folder)
    
    def select_output_folder(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir.set(folder)
    
    def log_status(self, message):
        """Append message to status text area."""
        self.status_text.config(state=tk.NORMAL)
        self.status_text.insert(tk.END, message)
        self.status_text.see(tk.END)
        self.status_text.config(state=tk.DISABLED)
        self.root.update_idletasks()
    
    def start_processing(self):
        """Start image processing with current UI settings."""
        # Validate input
        input_path = Path(self.input_dir.get()) if self.input_dir.get() else None
        if not input_path or not input_path.exists():
            messagebox.showerror("Error", "Please select a valid input folder.")
            return
        
        max_width = int(self.max_width.get())
        watermark_enabled = self.watermark_enabled.get()
        watermark_path = DEFAULT_WATERMARK_PATH if watermark_enabled else None
        
        output_dir_str = self.output_dir.get().strip()
        output_dir = Path(output_dir_str) if output_dir_str else None
        output_suffix = self.output_suffix.get()
        quality_ui = self.quality.get()
        jpeg_quality = quality_ui * 10  # Map 1-10 to 10-100
        process_first_only = self.process_first_only.get()
        
        # Clear status
        self.status_text.config(state=tk.NORMAL)
        self.status_text.delete(1.0, tk.END)
        self.status_text.config(state=tk.DISABLED)
        
        # Process images
        self.root.after(100, lambda: self._process_images(
            input_path,
            max_width,
            watermark_enabled,
            watermark_path,
            output_dir,
            output_suffix,
            jpeg_quality,
            process_first_only
        ))
    
    def _process_images(
        self,
        input_path: Path,
        max_width: int,
        watermark_enabled: bool,
        watermark_path: Optional[Path],
        output_dir: Optional[Path],
        output_suffix: str,
        jpeg_quality: int,
        process_first_only: bool
    ):
        """Process images in a separate callback to keep UI responsive."""
        try:
            run(
                input_path,
                max_width,
                watermark_enabled,
                watermark_path,
                output_dir,
                output_suffix,
                jpeg_quality,
                process_first_only,
                status_callback=self.log_status
            )
        except Exception as exc:
            self.log_status(f"ERROR: {exc}\n")
            messagebox.showerror("Processing Error", str(exc))


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch watermark JPG images.")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path(r"E:\\AUTOPOLAR\\FOTO\\selez_watemarked"),
        help="Input directory containing images (default: E:\\AUTOPOLAR\\FOTO\\selez_watemarked)",
    )
    parser.add_argument(
        "--watermark",
        type=Path,
        default=DEFAULT_WATERMARK_PATH,
        help="Path to watermark PNG (default: LOGO.png in script directory)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all images (omit to run a single-image test)",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Use command-line interface instead of GUI",
    )
    parser.add_argument(
        "--max-width",
        type=int,
        default=960,
        help="Maximum width for resizing (default: 960)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: same as input)",
    )
    parser.add_argument(
        "--output-suffix",
        type=str,
        default="-wm",
        help="Output suffix (default: -wm)",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=3,
        choices=range(1, 11),
        help="JPEG quality 1-10 (default: 3)",
    )
    parser.add_argument(
        "--no-watermark",
        action="store_true",
        help="Disable watermark",
    )
    return parser.parse_args(list(argv))


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    
    # Use CLI mode if --cli flag is provided
    if args.cli:
        # CLI mode
        jpeg_quality = args.quality * 10  # Map 1-10 to 10-100
        watermark_enabled = not args.no_watermark
        watermark_path = args.watermark if watermark_enabled else None
        
        run(
            args.input,
            args.max_width,
            watermark_enabled,
            watermark_path,
            args.output_dir,
            args.output_suffix,
            jpeg_quality,
            not args.all,  # process_first_only is opposite of --all
            status_callback=lambda msg: print(msg, end="")
        )
    else:
        # GUI mode (default)
        root = tk.Tk()
        app = WatermarkerGUI(root)
        root.mainloop()



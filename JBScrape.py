#!/usr/bin/env python3
"""
JBScrape - iOS Jailbreak Device Finder
Find iPhones with specific iOS versions on eBay and Swappa
Jailbreakable ranges: iOS 16.0-16.7.2 and iOS 17.0-17.3.1
With --legacy: iPhone 11 series and older, any iOS up to 26.0.1
OCR of listing photos is ON by default (disable with --no-ocr)

Usage:
    python JBScrape.py                           # Interactive mode (eBay ~10 min, default)
    python JBScrape.py --legacy                  # + iPhone 11 & older up to iOS 26.0.1
    python JBScrape.py --a12-a13                 # + iPhone XS/XR and iPhone 11 series up to iOS 26.0.1
    python JBScrape.py --sites swappa            # Swappa only (slow ~20 min)
    python JBScrape.py --sites ebay swappa       # Both sites (slow ~30 min)
    python JBScrape.py --no-ocr                  # Disable photo OCR
    python JBScrape.py --no-headless             # Show browser
    python JBScrape.py --note                    # Create Notes app entry
"""

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.firefox.service import Service as FirefoxService
from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.firefox import GeckoDriverManager
import json
import time
import re
import os
import io
import subprocess
import urllib.request
from datetime import datetime
from urllib.parse import quote_plus
from collections import OrderedDict
import argparse

# Optional OCR stack (only required when --ocr is used)
try:
    from PIL import Image
    import pytesseract
    _OCR_OK = True
except Exception:
    _OCR_OK = False


class JBScraper:
    """Unified scraper for finding iPhones with specific iOS versions"""

    def __init__(self, delay=1.5, headless=True, ocr=True, ocr_max_images=6,
                  legacy=False, a12_a13=False, browser='chrome'):
        self.delay = delay
        self.headless = headless
        self.browser = browser
        self.driver = None
        self.all_listings = []
        # OCR is on by default; disable with --no-ocr
        self.ocr = ocr and _OCR_OK
        self.ocr_max_images = ocr_max_images
        # Legacy mode: iPhone 11 series and older, up to iOS 26.0.1
        self.legacy = legacy
        # A12/A13 mode: iPhone XS/XR and later, up to iOS 26.0.1 (for checkm8 compatibility)
        self.a12_a13 = a12_a13
        if ocr and not _OCR_OK:
            print("WARNING: OCR is enabled but Pillow/pytesseract are not installed. "
                  "Install with: pip install pillow pytesseract  (and: brew install tesseract). "
                  "Continuing without OCR (pass --no-ocr to silence this).")

    def _fix_chromedriver_macos(self, driver_path):
        """Remove macOS quarantine attribute that blocks chromedriver execution"""
        if os.uname().sysname != 'Darwin':
            return False
        try:
            subprocess.run(['xattr', '-cr', driver_path], check=True, capture_output=True)
            return True
        except Exception:
            return False

    def _init_chrome(self):
        """Initialize Chrome browser on demand"""
        chrome_options = ChromeOptions()
        if self.headless:
            chrome_options.add_argument('--headless=new')
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')
        chrome_options.add_argument('--window-size=1920,1080')
        # Use generic user agent for better cross-platform compatibility
        chrome_options.add_argument('user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')

        print("Initializing Chrome browser...")

        # Try multiple driver sources in order of preference
        driver_paths = []

        # 1. Check for system chromedriver in common Linux locations
        for path in ['/usr/bin/chromedriver', '/usr/local/bin/chromedriver']:
            if os.path.exists(path):
                driver_paths.append(path)

        # 2. Check for Homebrew chromedriver (macOS)
        for path in ['/opt/homebrew/bin/chromedriver', '/usr/local/bin/chromedriver']:
            if os.path.exists(path):
                driver_paths.append(path)

        # 3. webdriver-manager
        try:
            driver_paths.append(ChromeDriverManager().install())
        except Exception:
            pass

        last_error = None
        for driver_path in driver_paths:
            try:
                service = ChromeService(driver_path)
                self.driver = webdriver.Chrome(service=service, options=chrome_options)
                return  # Success
            except Exception as e:
                last_error = e
                # If macOS quarantine issue (exit code -9), try to fix it
                if 'Status code was: -9' in str(e) or 'unexpectedly exited' in str(e):
                    if self._fix_chromedriver_macos(driver_path):
                        try:
                            service = ChromeService(driver_path)
                            self.driver = webdriver.Chrome(service=service, options=chrome_options)
                            return  # Success after fix
                        except Exception as retry_error:
                            last_error = retry_error

        # All attempts failed
        raise RuntimeError(
            f"Failed to start chromedriver. Last error: {last_error}\n\n"
            "On macOS, try: brew install --cask chromedriver && xattr -cr /opt/homebrew/bin/chromedriver\n"
            "On Linux, ensure chromedriver is installed and in PATH."
        )

    def _init_firefox(self):
        """Initialize Firefox browser on demand"""
        firefox_options = FirefoxOptions()
        if self.headless:
            firefox_options.add_argument('--headless')
        firefox_options.add_argument('--width=1920')
        firefox_options.add_argument('--height=1080')
        # Use a Firefox user agent so eBay/Swappa serve us the normal pages
        firefox_options.set_preference("general.useragent.override", "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0")

        print("Initializing Firefox browser...")

        # Try multiple driver sources in order of preference
        driver_paths = []

        # 1. Check for system geckodriver in common Linux locations
        for path in ['/usr/bin/geckodriver', '/usr/local/bin/geckodriver']:
            if os.path.exists(path):
                driver_paths.append(path)

        # 2. webdriver-manager
        try:
            driver_paths.append(GeckoDriverManager().install())
        except Exception:
            pass

        last_error = None
        for driver_path in driver_paths:
            try:
                service = FirefoxService(driver_path)
                self.driver = webdriver.Firefox(service=service, options=firefox_options)
                return  # Success
            except Exception as e:
                last_error = e

        # All attempts failed
        raise RuntimeError(
            f"Failed to start geckodriver. Last error: {last_error}\n\n"
            "On Linux, install geckodriver: apt install firefox-geckodriver (or put it in PATH)."
        )

    def _init_browser(self):
        """Initialize browser on demand"""
        if self.driver:
            return

        if self.browser == 'firefox':
            self._init_firefox()
        else:
            self._init_chrome()

    def close(self):
        """Close browser"""
        if getattr(self, 'driver', None):
            self.driver.quit()
            self.driver = None

    def __del__(self):
        self.close()

    # ==================== iOS Version Utilities ====================

    # Jailbreakable iOS versions
    JAILBREAKABLE = {
        16: ['16', '16.0', '16.0.1', '16.0.2', '16.0.3',
             '16.1', '16.1.1', '16.1.2',
             '16.2', '16.2.1',
             '16.3', '16.3.1',
             '16.4', '16.4.1',
             '16.5', '16.5.1',
             '16.6', '16.6.1',
             '16.7', '16.7.1', '16.7.2'],  # 16.7.2 is max jailbreakable
        17: ['17', '17.0', '17.0.1', '17.0.2', '17.0.3',
             '17.1', '17.1.1', '17.1.2',
             '17.2', '17.2.1',
             '17.3', '17.3.1'],  # 17.3.1 is max jailbreakable
    }

    def generate_version_queries(self, major_versions):
        """Generate queries for jailbreakable iOS versions only"""
        queries = []

        for major in major_versions:
            major = int(major)

            if major in self.JAILBREAKABLE:
                # Only search for known jailbreakable versions
                for ver in self.JAILBREAKABLE[major]:
                    queries.append(f'iPhone "iOS {ver}"')
                    if ver == str(major):  # Base version without quotes too
                        queries.append(f'iPhone iOS {ver}')
            else:
                # Unknown major version - search base only
                queries.append(f'iPhone "iOS {major}"')
                queries.append(f'iPhone iOS {major}')

        return queries

    def extract_ios_version(self, text):
        """Extract iOS version from text"""
        if not text:
            return None
        text_lower = text.lower()
        match = re.search(r'\bios\s*(\d+(?:\.\d+)?(?:\.\d+)?)\b', text_lower)
        if match:
            return f"iOS {match.group(1)}"
        return None

    def is_device_compatible(self, title, ios_major):
        """
        Check if device can actually run the claimed iOS version.
        Filters out impossible combinations like iPhone 4 with iOS 16.
        """
        title_lower = title.lower()
        ios_major = int(ios_major)

        # iOS 16 requires iPhone 8 or later (A11 chip)
        # iOS 17 requires iPhone XS or later (A12 chip)

        # Devices that CANNOT run iOS 16+
        ios16_incompatible = [
            'iphone 4', 'iphone 5', 'iphone 6', 'iphone 7',
            'iphone se ' # Original SE (but not SE 2nd/3rd gen)
        ]

        # Devices that CANNOT run iOS 17+
        ios17_incompatible = ios16_incompatible + [
            'iphone 8', 'iphone x '  # Note: XS/XR CAN run iOS 17
        ]

        # Check for false positives
        if ios_major >= 16:
            for old_device in ios16_incompatible:
                if old_device in title_lower:
                    # Make sure it's not a newer device (e.g., "iPhone 14" contains no old device pattern)
                    # Check for false matches like "iPhone 4" in "iPhone 14"
                    if 'iphone 4' in title_lower and 'iphone 14' not in title_lower:
                        return False
                    if 'iphone 5' in title_lower and 'iphone 15' not in title_lower:
                        return False
                    if 'iphone 6' in title_lower and 'iphone 16' not in title_lower and '6s' not in title_lower:
                        return False
                    if 'iphone 7' in title_lower and '7 plus' not in title_lower:
                        # iPhone 7/7 Plus cannot run iOS 16
                        return False
                    if 'iphone se ' in title_lower and ('2nd' not in title_lower and '3rd' not in title_lower and '2020' not in title_lower and '2022' not in title_lower):
                        return False

        if ios_major >= 17:
            # iPhone 8/8 Plus and iPhone X cannot run iOS 17
            if 'iphone 8' in title_lower and 'iphone 18' not in title_lower:
                return False
            if 'iphone x ' in title_lower or title_lower.endswith('iphone x'):
                # But XS, XR, XS Max CAN run iOS 17
                if 'xs' not in title_lower and 'xr' not in title_lower:
                    return False

        return True

    def matches_target_versions(self, text, target_majors):
        """Check if text contains iOS version matching target majors (16, 17, etc.)"""
        if not text or '?' in text:
            return False
        text_lower = text.lower()
        for major in target_majors:
            pattern = rf'\bios\s*{major}(?:\.\d+)?(?:\.\d+)?\b'
            if re.search(pattern, text_lower):
                return True
        return False

    def is_jailbreakable_version(self, ios_version):
        """Check if the iOS version is actually jailbreakable"""
        if not ios_version:
            return False

        # Extract version number (e.g., "iOS 16.5.1" -> "16.5.1")
        ver = ios_version.replace('iOS ', '').strip()

        # Check against known jailbreakable versions
        for major, versions in self.JAILBREAKABLE.items():
            if ver in versions:
                return True

        # Special case: "iOS 16" or "iOS 17" without minor version
        # Accept base versions as potentially jailbreakable
        if ver in ['16', '17']:
            return True

        return False

    # ==================== Legacy / extended acceptance ====================

    # Newest iOS reachable in --legacy mode (iPhone 11 series and older).
    LEGACY_MAX_IOS = (26, 0, 1)
    # device_order from get_device_info(): iPhone 12+ are <= 16, so >= 17 means
    # "iPhone 11 series and older" (11 Pro Max=17 ... older). Excludes iPhone 12+.
    LEGACY_MIN_DEVICE_ORDER = 17

    @staticmethod
    def _ver_tuple(ios_version):
        """'iOS 26.0.1' -> (26, 0, 1); missing parts default to 0."""
        ver = (ios_version or '').replace('iOS', '').strip()
        nums = []
        for p in ver.split('.')[:3]:
            try:
                nums.append(int(p))
            except ValueError:
                nums.append(0)
        while len(nums) < 3:
            nums.append(0)
        return tuple(nums)

    def is_legacy_device(self, text):
        """
        True if the listing is an iPhone 11 series or older model
        (i.e. NOT iPhone 12 or newer). Used by --legacy mode.
        """
        name, order = self.get_device_info(text)
        return name != 'Other iPhone' and order >= self.LEGACY_MIN_DEVICE_ORDER

    def is_a12_a13_device(self, text):
        """
        True if the listing is an iPhone XS/XR or iPhone 11 series
        (A12/A13 chips). Used by --a12-a13 mode.
        """
        name, order = self.get_device_info(text)
        # Orders for A12/A13 devices: 
        # iPhone 11 Pro Max (17), iPhone 11 Pro (18), iPhone 11 (19),
        # iPhone XS Max (20), iPhone XS (21), iPhone XR (22)
        a12_a13_orders = {17, 18, 19, 20, 21, 22}
        return name != 'Other iPhone' and order in a12_a13_orders

    def target_majors(self, base_majors):
        """
        Major versions to search/match. In legacy mode we also look for
        iOS 18 and iOS 26 (17.x already covers 17.4-17.7.x via matching).
        In a12_a13 mode we also look for iOS 18 and iOS 26.
        """
        majors = [int(m) for m in base_majors]
        if self.legacy:
            for extra in (18, 26):
                if extra not in majors:
                    majors.append(extra)
        if self.a12_a13:
            for extra in (18, 26):
                if extra not in majors:
                    majors.append(extra)
        return majors

    def accepts_version(self, ios_version, text):
        """
        Final gate: is this (device, iOS version) an accepted jailbreak target?

        - Default: the 16.x / 17.x jailbreakable whitelist (any compatible device).
        - --legacy: additionally, iPhone 11 series and older running anything up
          to iOS 26.0.1 (checkm8/older-hardware style coverage).
        - --a12-a13: additionally, iPhone XS/XR and iPhone 11 series (A12/A13) running
          iOS 18.0 up to 26.0.1.
        """
        if not ios_version:
            return False
        if self.is_jailbreakable_version(ios_version):
            return True
        if self.legacy and self.is_legacy_device(text):
            vt = self._ver_tuple(ios_version)
            if (12, 0, 0) <= vt <= self.LEGACY_MAX_IOS:
                return True
        if self.a12_a13 and self.is_a12_a13_device(text):
            return True
        return False

    # ==================== Image OCR ====================

    def extract_ios_version_ocr(self, text):
        """
        Looser iOS extraction for OCR'd Settings > About screens.

        On a real About screen the label ("Software Version" / "iOS Version")
        is left-aligned and the value ("17.3.1") is right-aligned, so OCR
        usually reads them on separate lines / far apart. So we don't require
        the keyword to sit next to the number: instead we (1) confirm some
        version context exists anywhere in the text, then (2) pick the first
        plausible iOS version token, preferring a known-jailbreakable one.
        """
        if not text:
            return None
        t = text.lower()
        # Gate on version context to avoid matching model IDs, prices, capacity
        if not re.search(r'\b(?:ios|ipados|version|software)\b', t):
            return None
        best = None
        for mo in re.finditer(r'\b(\d{2})\.(\d{1,2})(?:\.(\d{1,2}))?\b', t):
            major, minor = int(mo.group(1)), int(mo.group(2))
            patch = int(mo.group(3)) if mo.group(3) else 0
            # Plausible modern iOS majors (12-18, then 26 - Apple skipped 19-25)
            if not ((12 <= major <= 18 or major == 26)
                    and 0 <= minor <= 9 and 0 <= patch <= 20):
                continue
            ver = f"{major}.{minor}" + (f".{patch}" if mo.group(3) else "")
            cand = f"iOS {ver}"
            if self.is_jailbreakable_version(cand):
                return cand  # prefer a known-jailbreakable match
            if best is None:
                best = cand
        return best

    def _download_image(self, url, timeout=15):
        """Download raw image bytes with a browser-like UA."""
        try:
            req = urllib.request.Request(
                url, headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)'})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:
            return None

    def _ocr_image_bytes(self, data):
        """Run tesseract OCR on raw image bytes, return recognized text."""
        if not data:
            return ''
        try:
            img = Image.open(io.BytesIO(data))
            # Upscale small thumbnails so the About-screen text is legible
            w, h = img.size
            if max(w, h) < 1000:
                scale = 1000 / max(w, h)
                img = img.resize((int(w * scale), int(h * scale)))
            return pytesseract.image_to_string(img)
        except Exception:
            return ''

    def _collect_page_image_urls(self, max_images=None):
        """
        Collect high-res image URLs from the currently loaded listing page.

        eBay serves thumbnails as s-l64/s-l140/etc; we rewrite those to
        s-l1600 to get full-resolution photos suitable for OCR.
        """
        if max_images is None:
            max_images = self.ocr_max_images
        urls = []
        try:
            imgs = self.driver.find_elements(By.TAG_NAME, 'img')
            for im in imgs:
                src = (im.get_attribute('src')
                       or im.get_attribute('data-src')
                       or im.get_attribute('data-zoom-src') or '')
                if not src.startswith('http'):
                    continue
                low = src.lower()
                is_cdn = ('ebayimg.com' in low or 'swappa' in low)
                is_img = low.split('?')[0].endswith(('.jpg', '.jpeg', '.png', '.webp'))
                if not (is_cdn or is_img):
                    continue
                # Upgrade eBay thumbnails to full resolution
                src = re.sub(r's-l\d+\.', 's-l1600.', src)
                if src not in urls:
                    urls.append(src)
                if len(urls) >= max_images:
                    break
        except Exception:
            pass
        return urls

    def _ocr_listing_ios(self, listing_url, major_versions, listing_text='',
                          navigate=True):
        """
        Try to deduce an accepted iOS version from a listing's photos.

        Downloads up to ocr_max_images gallery images, OCRs each, and looks
        for an About-screen version string. listing_text (title/description)
        is used for device-tier checks in --legacy mode. Returns "iOS X.Y.Z"
        or None.
        """
        if not self.ocr or not listing_url:
            return None
        try:
            if navigate:
                self.driver.get(listing_url)
                time.sleep(1.5)
            targets = set(self.target_majors(major_versions))
            for image_url in self._collect_page_image_urls():
                text = self._ocr_image_bytes(self._download_image(image_url))
                ver = self.extract_ios_version_ocr(text)
                if not ver:
                    continue
                major = int(ver.replace('iOS ', '').split('.')[0])
                if major in targets and self.accepts_version(ver, listing_text):
                    return ver
        except Exception:
            pass
        return None

    # ==================== eBay Scraper ====================

    def search_ebay(self, major_versions, max_pages=2, verbose=True):
        """Search eBay for iPhones with specific iOS versions"""
        self._init_browser()

        search_majors = self.target_majors(major_versions)
        min_major = str(min(search_majors))
        queries = self.generate_version_queries(search_majors)
        seen_ids = set()
        listings = []
        ocr_candidates = OrderedDict()  # item_id -> {url, title} (no iOS in title)

        if verbose:
            print(f"\n{'='*60}")
            print("SEARCHING EBAY")
            print(f"{'='*60}")
            print(f"Target iOS majors: {', '.join(str(v) for v in search_majors)}"
                  + (" (legacy: iPhone 11 series & older up to iOS 26.0.1)"
                     if self.legacy else "")
                  + (" (a12-a13: iPhone XS/XR and iPhone 11 series up to iOS 26.0.1)"
                     if self.a12_a13 else ""))
            print(f"Total queries to run: {len(queries)}")

        for i, query in enumerate(queries, 1):
            if verbose:
                print(f"\n[{i}/{len(queries)}] {query}")

            encoded_query = quote_plus(query)
            new_count = 0

            for page in range(1, max_pages + 1):
                # eBay search URL with Cell Phones category and Used condition
                url = f"https://www.ebay.com/sch/i.html?_nkw={encoded_query}&_sacat=9355&LH_ItemCondition=3000&_pgn={page}"

                try:
                    self.driver.get(url)
                    time.sleep(2)

                    # Find listings - try multiple selectors
                    items = self.driver.find_elements(By.CSS_SELECTOR, 'li[data-listingid]')
                    if not items:
                        items = self.driver.find_elements(By.CSS_SELECTOR, '.srp-list > li.s-card')

                    if not items:
                        break

                    for item in items:
                        try:
                            listing = self._parse_ebay_item(item)
                            if not listing or not listing.get('title'):
                                continue

                            item_id = listing.get('item_id', '')
                            title = listing.get('title', '')

                            # Skip duplicates
                            if item_id in seen_ids:
                                continue

                            # Extract and validate iOS version from title
                            ios_ver = self.extract_ios_version(title)
                            if not ios_ver:
                                # No iOS version in the title. If OCR is enabled,
                                # queue plausible iPhone listings for image OCR.
                                # Gate on the LOWEST target major so devices that
                                # only run the older iOS (e.g. iPhone 8 -> iOS 16)
                                # are still queued for OCR.
                                if (self.ocr and 'iphone' in title.lower()
                                        and item_id and item_id not in ocr_candidates
                                        and item_id not in seen_ids):
                                    if self.is_device_compatible(title, min_major):
                                        ocr_candidates[item_id] = {
                                            'item_id': item_id,
                                            'url': listing.get('url', ''),
                                            'title': title,
                                            'price': listing.get('price', ''),
                                        }
                                continue

                            if not self.matches_target_versions(title, search_majors):
                                continue

                            # Check device compatibility (filter impossible combos like iPhone 4 + iOS 16)
                            ios_major = ios_ver.replace('iOS ', '').split('.')[0]
                            if not self.is_device_compatible(title, ios_major):
                                continue

                            # Final acceptance (jailbreakable whitelist, or legacy range)
                            if not self.accepts_version(ios_ver, title):
                                continue

                            seen_ids.add(item_id)
                            listing['ios_version'] = ios_ver
                            listing['ios_source'] = 'title'
                            listing['source'] = 'ebay'
                            listings.append(listing)
                            new_count += 1

                        except Exception:
                            continue

                    time.sleep(self.delay)

                except Exception as e:
                    if verbose:
                        print(f"  Error: {e}")
                    break

            if verbose:
                if new_count > 0:
                    print(f"  Found {new_count} new listings")

        # OCR pass: visit queued listings that had no iOS version in the title
        # and try to read the version off a Settings > About screenshot.
        if self.ocr and ocr_candidates:
            if verbose:
                print(f"\n{'='*60}")
                print(f"OCR PASS (eBay): {len(ocr_candidates)} listings without iOS in title")
                print(f"{'='*60}")
            for idx, cand in enumerate(ocr_candidates.values(), 1):
                if cand['item_id'] in seen_ids or not cand.get('url'):
                    continue
                if verbose:
                    print(f"  [{idx}/{len(ocr_candidates)}] OCR: {cand['title'][:60]}")
                ios_ver = self._ocr_listing_ios(cand['url'], major_versions,
                                                listing_text=cand['title'])
                if not ios_ver:
                    continue
                ios_major = ios_ver.replace('iOS ', '').split('.')[0]
                if not self.is_device_compatible(cand['title'], ios_major):
                    continue
                seen_ids.add(cand['item_id'])
                listings.append({
                    'item_id': cand['item_id'],
                    'url': cand['url'],
                    'title': cand['title'],
                    'price': cand.get('price', ''),
                    'ios_version': ios_ver,
                    'ios_source': 'ocr',
                    'source': 'ebay',
                    'scraped_at': datetime.now().isoformat(),
                })
                if verbose:
                    print(f"    FOUND via OCR: {ios_ver}")
                time.sleep(self.delay)

        if verbose:
            print(f"\n{'='*60}")
            print(f"eBay Total: {len(listings)} unique listings")
            print(f"{'='*60}")

        return listings

    def _parse_ebay_item(self, item):
        """Parse a single eBay listing element"""
        listing = {'scraped_at': datetime.now().isoformat()}

        try:
            # Item ID
            item_id = item.get_attribute('data-listingid')
            if item_id:
                listing['item_id'] = item_id

            # URL
            for selector in ['a[href*="/itm/"]', 'a.s-card__link', 'a']:
                try:
                    link_elem = item.find_element(By.CSS_SELECTOR, selector)
                    href = link_elem.get_attribute('href')
                    if href and '/itm/' in href:
                        listing['url'] = href
                        if not listing.get('item_id'):
                            match = re.search(r'/itm/(\d+)', href)
                            if match:
                                listing['item_id'] = match.group(1)
                        break
                except:
                    continue

            # Title
            for selector in ['.s-card__title', '.s-item__title', '[class*="title"]', 'h3', 'span']:
                try:
                    title_elem = item.find_element(By.CSS_SELECTOR, selector)
                    text = title_elem.text.strip()
                    if text and len(text) > 5:
                        listing['title'] = text
                        break
                except:
                    continue

            # Price
            for selector in ['.s-card__price', '.s-item__price', '[class*="price"]']:
                try:
                    price_elem = item.find_element(By.CSS_SELECTOR, selector)
                    text = price_elem.text.strip()
                    if text and '$' in text:
                        listing['price'] = text.split('\n')[0]  # First line only
                        break
                except:
                    continue

            return listing

        except Exception:
            return None

    # ==================== Swappa Scraper ====================

    def search_swappa(self, major_versions, max_listings_per_model=20, verbose=True):
        """
        Search Swappa for iPhones with specific iOS versions.
        Visits each listing page and checks ONLY seller description (not comments).
        """
        self._init_browser()

        # iPhone models to search
        models = [
            'apple-iphone-15-pro-max', 'apple-iphone-15-pro', 'apple-iphone-15-plus', 'apple-iphone-15',
            'apple-iphone-14-pro-max', 'apple-iphone-14-pro', 'apple-iphone-14-plus', 'apple-iphone-14',
            'apple-iphone-13-pro-max', 'apple-iphone-13-pro', 'apple-iphone-13-mini', 'apple-iphone-13',
            'apple-iphone-12-pro-max', 'apple-iphone-12-pro', 'apple-iphone-12-mini', 'apple-iphone-12',
            'apple-iphone-11-pro-max', 'apple-iphone-11-pro', 'apple-iphone-11',
            'apple-iphone-xs-max', 'apple-iphone-xs', 'apple-iphone-xr', 'apple-iphone-x',
            'apple-iphone-se-3rd-gen', 'apple-iphone-se-2nd-gen',
            'apple-iphone-8-plus', 'apple-iphone-8',
        ]

        seen_ids = set()
        listings = []

        if verbose:
            print(f"\n{'='*60}")
            print("SEARCHING SWAPPA")
            print(f"{'='*60}")
            print(f"Target iOS versions: {', '.join(str(v) for v in major_versions)}")
            print(f"Models to search: {len(models)}")
            print("(Checking seller descriptions only, not comments)")

        for i, model in enumerate(models, 1):
            if verbose:
                print(f"\n[{i}/{len(models)}] {model}")

            url = f"https://swappa.com/listings/{model}"

            try:
                self.driver.get(url)
                time.sleep(2)

                # Get listing URLs
                listing_links = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    'a[href*="/listing/view/"]'
                )

                # Get unique listing URLs
                listing_urls = []
                for link in listing_links:
                    href = link.get_attribute('href')
                    if href:
                        listing_id = href.split('/')[-1]
                        if listing_id not in seen_ids:
                            seen_ids.add(listing_id)
                            listing_urls.append((listing_id, href))
                            if len(listing_urls) >= max_listings_per_model:
                                break

                # Visit each listing and check seller description
                model_found = 0
                for listing_id, listing_url in listing_urls:
                    result = self._check_swappa_listing(listing_id, listing_url, major_versions)
                    if result:
                        listings.append(result)
                        model_found += 1
                        if verbose:
                            print(f"  FOUND: {result['ios_version']} - {listing_id}")
                    time.sleep(0.5)

                if verbose and model_found == 0:
                    print(f"  No iOS listings found")

            except Exception as e:
                if verbose:
                    print(f"  Error: {e}")
                continue

        if verbose:
            print(f"\n{'='*60}")
            print(f"Swappa Total: {len(listings)} listings")
            print(f"{'='*60}")

        return listings

    def _check_swappa_listing(self, listing_id, listing_url, major_versions):
        """
        Check a single Swappa listing for iOS version in SELLER DESCRIPTION ONLY.
        Extracts from JSON-LD and Damage Description, NOT from comments.
        """
        try:
            self.driver.get(listing_url)
            time.sleep(1.5)

            seller_text = ""

            # 1. Extract from JSON-LD schema (most reliable - seller's description)
            try:
                scripts = self.driver.find_elements(By.CSS_SELECTOR, 'script[type="application/ld+json"]')
                for script in scripts:
                    content = script.get_attribute('innerHTML')
                    if '"description"' in content:
                        # Extract description field from JSON
                        match = re.search(r'"description"\s*:\s*"([^"]+)"', content)
                        if match:
                            seller_text += match.group(1) + " "
            except:
                pass

            # 2. Get the Damage Description section (seller-provided)
            try:
                # Find "Damage Description" header and get next sibling
                damage_desc = self.driver.find_element(By.XPATH,
                    "//h3[contains(text(),'Damage Description')]/following-sibling::div[1]")
                seller_text += damage_desc.text + " "
            except:
                pass

            # 3. Get page title (h1)
            try:
                h1 = self.driver.find_element(By.TAG_NAME, 'h1')
                seller_text += h1.text + " "
            except:
                pass

            # 4. Get price
            price = ""
            try:
                price_elem = self.driver.find_element(By.CSS_SELECTOR, '[itemprop="price"]')
                price = f"${price_elem.get_attribute('content') or price_elem.text}"
            except:
                pass

            # Check if iOS version in seller text
            ios_ver = self.extract_ios_version(seller_text)
            ios_source = 'description'

            if ios_ver and self.matches_target_versions(
                    seller_text, self.target_majors(major_versions)):
                pass  # found a usable version in the description
            else:
                ios_ver = None

            # OCR fallback: read the version off a Settings > About screenshot.
            # The listing page is already loaded, so no extra navigation needed.
            if not ios_ver and self.ocr:
                ocr_ver = self._ocr_listing_ios(listing_url, major_versions,
                                                listing_text=seller_text, navigate=False)
                if ocr_ver:
                    ios_ver = ocr_ver
                    ios_source = 'ocr'

            if not ios_ver:
                return None

            # Final acceptance (jailbreakable whitelist, or legacy range)
            if not self.accepts_version(ios_ver, seller_text):
                return None

            # Check device compatibility
            ios_major = ios_ver.replace('iOS ', '').split('.')[0]
            if not self.is_device_compatible(seller_text, ios_major):
                return None

            return {
                'item_id': listing_id,
                'url': listing_url,
                'title': seller_text[:100].strip(),
                'ios_version': ios_ver,
                'ios_source': ios_source,
                'price': price,
                'source': 'swappa',
                'scraped_at': datetime.now().isoformat()
            }

        except Exception:
            return None

    # ==================== Results Processing ====================

    def get_device_info(self, title):
        """Extract device model from title and return (model_name, sort_order)"""
        title_lower = title.lower()

        device_map = [
            ('15 pro max', 'iPhone 15 Pro Max', 1),
            ('15 pro', 'iPhone 15 Pro', 2),
            ('15 plus', 'iPhone 15 Plus', 3),
            ('iphone 15', 'iPhone 15', 4),
            ('14 pro max', 'iPhone 14 Pro Max', 5),
            ('14 pro', 'iPhone 14 Pro', 6),
            ('14 plus', 'iPhone 14 Plus', 7),
            ('iphone 14', 'iPhone 14', 8),
            ('13 pro max', 'iPhone 13 Pro Max', 9),
            ('13 pro', 'iPhone 13 Pro', 10),
            ('13 mini', 'iPhone 13 Mini', 11),
            ('iphone 13', 'iPhone 13', 12),
            ('12 pro max', 'iPhone 12 Pro Max', 13),
            ('12 pro', 'iPhone 12 Pro', 14),
            ('12 mini', 'iPhone 12 Mini', 15),
            ('iphone 12', 'iPhone 12', 16),
            ('11 pro max', 'iPhone 11 Pro Max', 17),
            ('11 pro', 'iPhone 11 Pro', 18),
            ('iphone 11', 'iPhone 11', 19),
            ('xs max', 'iPhone XS Max', 20),
            ('iphone xs', 'iPhone XS', 21),
            ('iphone xr', 'iPhone XR', 22),
            ('iphone x', 'iPhone X', 23),
            ('se 3', 'iPhone SE 3rd Gen', 24),
            ('se 2022', 'iPhone SE 3rd Gen', 24),
            ('3rd gen', 'iPhone SE 3rd Gen', 24),
            ('se 2', 'iPhone SE 2nd Gen', 25),
            ('se 2020', 'iPhone SE 2nd Gen', 25),
            ('2nd gen', 'iPhone SE 2nd Gen', 25),
            ('iphone se', 'iPhone SE', 26),
            ('8 plus', 'iPhone 8 Plus', 27),
            ('iphone 8', 'iPhone 8', 28),
            ('iphone 7', 'iPhone 7', 29),
        ]

        for pattern, name, order in device_map:
            if pattern in title_lower:
                return name, order

        return 'Other iPhone', 50

    def parse_price(self, price_str):
        """Parse price string to float"""
        if not price_str:
            return 999999
        price_str = price_str.replace('$', '').replace(',', '').strip()
        try:
            return float(price_str.split()[0])
        except:
            return 999999

    def process_results(self, listings):
        """Process and enrich listings with device info and price parsing"""
        for listing in listings:
            title = listing.get('title', '')
            device, order = self.get_device_info(title)
            listing['device'] = device
            listing['device_order'] = order
            listing['price_num'] = self.parse_price(listing.get('price', ''))
            listing['is_jailbroken'] = 'jailbr' in title.lower()

            # Extract storage
            storage_match = re.search(r'(\d+)\s*[GT]B', title, re.I)
            if storage_match:
                listing['storage'] = storage_match.group(0)

        # Sort by device order, then by price
        listings.sort(key=lambda x: (x['device_order'], x['price_num']))

        return listings

    def group_by_device(self, listings):
        """Group listings by device model"""
        grouped = OrderedDict()
        for listing in listings:
            device = listing.get('device', 'Other')
            if device not in grouped:
                grouped[device] = []
            grouped[device].append(listing)
        return grouped

    # ==================== Output ====================

    def save_json(self, listings, filename):
        """Save results to JSON file"""
        results = {
            'searched_at': datetime.now().isoformat(),
            'total_count': len(listings),
            'listings': listings
        }
        with open(filename, 'w') as f:
            json.dump(results, f, indent=2)
        print(f"Saved {len(listings)} listings to {filename}")

    def create_notes_entry(self, listings, title="JBScrape Results"):
        """Create a note file (cross-platform alternative to macOS Notes)"""
        processed = self.process_results(listings)
        grouped = self.group_by_device(processed)

        # Build plain text content
        lines = []
        lines.append(f"{len(listings)} listings | {datetime.now().strftime('%b %d, %Y %H:%M')}")
        lines.append("=" * 60)

        for device, items in grouped.items():
            lines.append(f"{device} ({len(items)})")
            lines.append("-" * 40)
            for item in items:
                price = item.get('price', 'N/A')
                ios = item.get('ios_version', '?')
                storage = item.get('storage', '')
                jb = ' [JB]' if item.get('is_jailbroken') else ''
                ocr = ' [OCR]' if item.get('ios_source') == 'ocr' else ''
                source = item.get('source', 'unknown')

                if source == 'ebay':
                    item_id = item.get('item_id', '')
                    url = f"https://www.ebay.com/itm/{item_id}"
                else:
                    url = item.get('url', '')

                lines.append(f"{price:12} | {storage:6} | {ios:12} | {source}{jb}{ocr} | {url}")
            lines.append("")  # Add spacing between device sections

        lines.append("=" * 60)
        lines.append("JB = Jailbroken | Generated by JBScrape")

        note_body = "\n".join(lines)
        
        # Create notes directory if it doesn't exist
        notes_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes")
        os.makedirs(notes_dir, exist_ok=True)
        
        # Save note to file
        safe_title = "".join(c for c in title if c.isalnum() or c in (' ', '-', '_')).rstrip()
        note_file = os.path.join(notes_dir, f"{safe_title}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
        
        with open(note_file, 'w') as f:
            f.write(note_body)
            
        print(f"Created note file: {note_file}")

    def display_results(self, listings, limit=30):
        """Display results in terminal"""
        processed = self.process_results(listings)
        grouped = self.group_by_device(processed)

        print(f"\n{'='*70}")
        print(f"RESULTS: {len(listings)} listings")
        print(f"{'='*70}")

        count = 0
        for device, items in grouped.items():
            if count >= limit:
                break
            print(f"\n{device} ({len(items)})")
            print("-" * 40)
            for item in items[:5]:  # Show max 5 per device
                if count >= limit:
                    break
                price = item.get('price', 'N/A')
                ios = item.get('ios_version', '?')
                storage = item.get('storage', '')
                jb = ' [JB]' if item.get('is_jailbroken') else ''
                ocr = ' [OCR]' if item.get('ios_source') == 'ocr' else ''
                source = item.get('source', '')
                print(f"  {price:12} | {storage:6} | {ios:12} | {source}{jb}{ocr}")
                count += 1


def interactive_mode():
    """Run in interactive mode with user prompts"""
    print("\n" + "="*60)
    print("  JBScrape - iOS Jailbreak Device Finder")
    print("="*60)
    print("\nSearching for jailbreakable versions:")
    print("  iOS 16.0 - 16.7.2")
    print("  iOS 17.0 - 17.3.1")
    print("  (+ legacy option: iPhone 11 & older up to iOS 26.0.1)")
    print("  (+ a12-a13 option: iPhone XS/XR and iPhone 11 series up to iOS 26.0.1)")

    # Fixed to jailbreakable versions only
    major_versions = [16, 17]

    # Get sites
    print("\nWhich sites do you want to search?")
    print("  1. eBay only (~10 min) (default)")
    print("  2. Swappa only (SLOW - ~20 minutes)")
    print("  3. Both (SLOW - ~30 minutes)")
    sites_input = input("Enter choice (1/2/3): ").strip() or "1"

    sites = []
    if sites_input == "1":
        sites = ['ebay']
    elif sites_input == "2":
        print("\n  WARNING: Swappa search is slow (~20 minutes)")
        print("  It visits each listing page individually to check iOS version.")
        confirm = input("  Continue? (y/N): ").strip().lower()
        if confirm != 'y':
            print("  Falling back to eBay only.")
            sites = ['ebay']
        else:
            sites = ['swappa']
    else:
        print("\n  WARNING: Searching both sites is slow (~30 minutes)")
        print("  Swappa visits each listing page individually to check iOS version.")
        confirm = input("  Continue with both? (y/N): ").strip().lower()
        if confirm != 'y':
            print("  Falling back to eBay only.")
            sites = ['ebay']
        else:
            sites = ['ebay', 'swappa']

    # Legacy devices (iPhone 11 series & older, up to iOS 26.0.1)?
    print("\nAlso include legacy devices (iPhone 11 series & older) up to iOS 26.0.1?")
    print("  (y/N): ", end="")
    use_legacy = input().strip().lower() == 'y'

    # A12/A13 devices (iPhone XS/XR and iPhone 11 series, up to iOS 26.0.1)?
    print("\nAlso include A12/A13 devices (iPhone XS/XR and iPhone 11 series) up to iOS 26.0.1?")
    print("  (y/N): ", end="")
    use_a12_a13 = input().strip().lower() == 'y'

    # OCR? (on by default)
    if _OCR_OK:
        print("\nOCR listing photos to read iOS version? (slower) (Y/n): ", end="")
        use_ocr = input().strip().lower() != 'n'
    else:
        use_ocr = False
        print("\n(OCR unavailable - install pillow, pytesseract, and tesseract to enable)")

    # Headless?
    print("\nShow browser window? (y/N): ", end="")
    show_browser = input().strip().lower() == 'y'

    # Browser choice?
    print("\nWhich browser to use? (1=Chrome (default), 2=Firefox): ", end="")
    browser_input = input().strip() or "1"
    browser = 'firefox' if browser_input == "2" else 'chrome'

    # Create note?
    print("Create note in Notes app? (Y/n): ", end="")
    create_note = input().strip().lower() != 'n'

    return major_versions, sites, show_browser, create_note, use_ocr, use_legacy, use_a12_a13, browser


def main():
    parser = argparse.ArgumentParser(
        description='JBScrape - Find jailbreakable iPhones (iOS 16.0-16.7.2, iOS 17.0-17.3.1)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python JBScrape.py                    # Search eBay, OCR on (~10 min, default)
  python JBScrape.py --legacy           # Also iPhone 11 & older up to iOS 26.0.1
  python JBScrape.py --a12-a13          # Also iPhone XS/XR and iPhone 11 series up to iOS 26.0.1
  python JBScrape.py --sites swappa     # Swappa only (slow ~20 min)
  python JBScrape.py --sites ebay swappa  # Both sites (slow ~30 min)
  python JBScrape.py --no-ocr           # Skip photo OCR (title/description only)
  python JBScrape.py --no-headless      # Show browser
  python JBScrape.py --browser firefox  # Use Firefox instead of Chrome
  python JBScrape.py --note             # Create note file
        """
    )

    parser.add_argument('--sites', nargs='+', choices=['ebay', 'swappa'],
                         default=['ebay'],
                         help='Sites to search (default: ebay). Note: swappa is slow (~20 min)')
    parser.add_argument('--pages', type=int, default=2,
                         help='Pages to search per eBay query (default: 2)')
    parser.add_argument('--delay', type=float, default=1.5,
                         help='Delay between requests (default: 1.5)')
    parser.add_argument('--legacy', action='store_true',
                         help='Also match iPhone 11 series and older running any iOS '
                              'up to 26.0.1 (checkm8/older-hardware coverage). '
                              'iPhone 12 and newer stay limited to the 16.x/17.x range.')
    parser.add_argument('--a12-a13', action='store_true',
                         help='Also match iPhone XS/XR and iPhone 11 series (A12/A13 chips) '
                              'running iOS 18.0 up to 26.0.1.')
    parser.add_argument('--no-ocr', action='store_true',
                         help='Disable photo OCR. OCR is ON by default: listing photos '
                              'are downloaded and the iOS version is read off '
                              'Settings > About screenshots when it is not in the text. '
                              'Requires: pip install pillow pytesseract; brew install tesseract')
    parser.add_argument('--ocr-images', type=int, default=6,
                         help='Max images to OCR per listing (default: 6)')
    parser.add_argument('--no-headless', action='store_true',
                         help='Show browser window')
    parser.add_argument('--browser', choices=['chrome', 'firefox'], default='chrome',
                         help='Browser to use (default: chrome)')
    parser.add_argument('--note', action='store_true',
                         help='Create note in Notes app')
    parser.add_argument('--output', '-o', type=str,
                         help='Output JSON filename')
    parser.add_argument('--interactive', '-i', action='store_true',
                         help='Run in interactive mode')

    args = parser.parse_args()

    # Fixed to jailbreakable versions only
    major_versions = [16, 17]

    # Interactive mode is default unless specific args are passed
    has_args = (args.sites != ['ebay'] or args.no_headless or args.note
                or args.output or args.no_ocr or args.legacy or args.a12_a13
                or args.browser != 'chrome')

    if args.interactive or not has_args:
        (major_versions, sites, show_browser,
         create_note, use_ocr, use_legacy, use_a12_a13, browser) = interactive_mode()
        headless = not show_browser
    else:
        sites = args.sites
        headless = not args.no_headless
        create_note = args.note
        use_ocr = not args.no_ocr
        use_legacy = args.legacy
        use_a12_a13 = args.a12_a13
        browser = args.browser

    # Create scraper
    scraper = JBScraper(delay=args.delay, headless=headless,
                        ocr=use_ocr, ocr_max_images=args.ocr_images,
                        legacy=use_legacy, a12_a13=use_a12_a13,
                        browser=browser)

    all_listings = []

    try:
        # Search eBay
        if 'ebay' in sites:
            ebay_listings = scraper.search_ebay(major_versions, max_pages=args.pages)
            all_listings.extend(ebay_listings)

        # Search Swappa
        if 'swappa' in sites:
            swappa_listings = scraper.search_swappa(major_versions)
            all_listings.extend(swappa_listings)

    finally:
        scraper.close()

    if not all_listings:
        print("\nNo listings found!")
        return

    # Process and display results
    processed = scraper.process_results(all_listings)
    scraper.display_results(processed)

    # Save JSON to script directory
    script_dir = os.path.dirname(os.path.abspath(__file__))
    output_file = args.output or os.path.join(script_dir, "jbscrape_results.json")
    scraper.save_json(processed, output_file)

    # Create note
    if create_note:
        title = "Jailbreakable iPhones"
        scraper.create_notes_entry(processed, title)

    print(f"\nDone! Found {len(all_listings)} total listings.")


if __name__ == "__main__":
    main()
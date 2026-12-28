// SPDX-License-Identifier: BSD-2-Clause-Patent
/*
 * Xiaomi Pad 6 Max 14 (yudi, SM8475) Novatek NT36532 SPI touchscreen driver
 * for the on-tablet Linux installer environment.
 *
 * Ported directly from our hardware-verified macOS driver (package/YudiTouchProbe.cpp):
 *   - QUP0 SE4 SPI4 @ 9.6 MHz, IRQ GPIO 21 (rising edge) + 16 ms polling fallback
 *   - Flashless cascade NT36532 IC (chip trim ID 0x32 0x65 0x03)
 *   - Loads novatek_nt36532_m80_fw_csot.bin via request_firmware() (from tablet's own
 *     vendor partition, zero proprietary firmware bundled in installer.img)
 *   - Reports landscape 2880x1800 multi-touch coordinates (gRot=1: x=sy, y=1799-sx)
 */
#include <linux/delay.h>
#include <linux/firmware.h>
#include <linux/input.h>
#include <linux/input/mt.h>
#include <linux/interrupt.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/workqueue.h>

#define NVT_EVENT_BUF        0x125800u
#define NVT_ENG_RST          0x7fff80u
#define NVT_CHIP_VER_TRIM    0x1fb104u
#define NVT_ENB_CASC         0x1fb12cu
#define NVT_SW_RST_SIF       0x1fb43eu
#define NVT_CRC_ERR_FLAG     0x1fb535u
#define NVT_G_ILM_CRC        0x1fb500u
#define NVT_G_DLM_CRC        0x1fb504u
#define NVT_BOOT_RDY         0x1fb50du
#define NVT_ILM_LEN          0x1fb518u
#define NVT_ILM_DES          0x1fb528u
#define NVT_DLM_DES          0x1fb52cu
#define NVT_DLM_LEN          0x1fb530u
#define NVT_TX_AUTO_COPY_EN  0x1fc925u

#define EVENT_HOST_CMD       0x50u
#define EVENT_FW_STATUS      0x51u
#define EVENT_RESET_COMPLETE 0x60u
#define EVENT_FW_INFO        0x78u
#define RESET_STATE_INIT     0xa0u
#define RESET_STATE_REK      0xa1u
#define RESET_STATE_MAX      0xafu

#define NVT_CHUNK            4096u
#define NVT_POINT_LEN        65u
#define NVT_MAX_FINGERS      10u
#define NVT_MAX_PARTS        64u
#define YUDI_SCREEN_W        2880u
#define YUDI_SCREEN_H        1800u
#define YUDI_FW_NAME         "qcom/sm8475/Xiaomi/yudi/novatek_nt36532_m80_fw_csot.bin"

static unsigned int rot = 1;
module_param(rot, uint, 0644);
MODULE_PARM_DESC(rot, "Touch coordinate rotation: 1=yudi landscape (default), 0/2/3=alt, 4=direct");

static bool debug;
module_param(debug, bool, 0644);
MODULE_PARM_DESC(debug, "Log first touch coordinates to dmesg");

struct nvt_part {
	u32 bin;
	u32 sram;
	u32 size;
	u32 crc;
};

struct yudi_nvt {
	struct spi_device *spi;
	struct input_dev *input;
	struct mutex lock;
	struct delayed_work poll_work;
	u8 *tx_buf;
	u8 *rx_buf;
	u8 *fw_buf;
	size_t fw_size;
	u32 span_x;
	u32 span_y;
	bool cascade_hdr;
	bool running;
	bool irq_enabled;
	bool prev_down;
	unsigned int zero_streak;
	unsigned int dbg_count;
	unsigned int part_count;
	struct nvt_part parts[NVT_MAX_PARTS];
};

static inline u32 nvt_le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static int nvt_spi_xfer(struct yudi_nvt *ts, const u8 *tx, u8 *rx, size_t len)
{
	struct spi_transfer xfer = {
		.tx_buf = tx,
		.rx_buf = rx,
		.len = len,
	};
	return spi_sync_transfer(ts->spi, &xfer, 1);
}

static int nvt_set_page(struct yudi_nvt *ts, u32 addr)
{
	ts->tx_buf[0] = 0xff;
	ts->tx_buf[1] = (addr >> 15) & 0xff;
	ts->tx_buf[2] = (addr >> 7) & 0xff;
	int ret = nvt_spi_xfer(ts, ts->tx_buf, NULL, 3);
	udelay(20);
	return ret;
}

static int nvt_write(struct yudi_nvt *ts, u32 addr, const u8 *data, size_t len)
{
	int ret;

	if (!len || len > NVT_CHUNK)
		return -EINVAL;
	ret = nvt_set_page(ts, addr);
	if (ret)
		return ret;
	ts->tx_buf[0] = (addr & 0x7fu) | 0x80u;
	memcpy(ts->tx_buf + 1, data, len);
	return nvt_spi_xfer(ts, ts->tx_buf, NULL, len + 1);
}

static int nvt_write8(struct yudi_nvt *ts, u32 addr, u8 val)
{
	return nvt_write(ts, addr, &val, 1);
}

static int nvt_write3(struct yudi_nvt *ts, u32 addr, u32 v)
{
	u8 b[3] = { v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff };

	return nvt_write(ts, addr, b, 3);
}

static int nvt_write4(struct yudi_nvt *ts, u32 addr, u32 v)
{
	u8 b[4] = { v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff, (v >> 24) & 0xff };

	return nvt_write(ts, addr, b, 4);
}

static int nvt_read(struct yudi_nvt *ts, u32 addr, u8 *out, size_t len)
{
	int ret;

	if (!len || len > NVT_CHUNK)
		return -EINVAL;
	ret = nvt_set_page(ts, addr);
	if (ret)
		return ret;
	memset(ts->tx_buf, 0, len + 2);
	ts->tx_buf[0] = addr & 0x7fu;
	ret = nvt_spi_xfer(ts, ts->tx_buf, ts->rx_buf, len + 2);
	if (ret)
		return ret;
	memcpy(out, ts->rx_buf + 2, len);
	return 0;
}

static void nvt_bootloader_reset(struct yudi_nvt *ts)
{
	nvt_write8(ts, NVT_SW_RST_SIF, 0x69);
	msleep(5);
}

static void nvt_stop_crc_reboot(struct yudi_nvt *ts)
{
	u8 flag = 0, after = 0, id[4] = { 0 };
	bool in_loop;
	int tries;

	nvt_read(ts, NVT_CRC_ERR_FLAG, &flag, 1);
	nvt_read(ts, NVT_CHIP_VER_TRIM, id, sizeof(id));
	in_loop = (id[0] == 0xfc) || (id[0] == 0xff && id[1] == 0xff && id[2] == 0xff);
	if (flag == 0xa5 && !in_loop)
		return;

	for (tries = 0; tries < 5; tries++) {
		nvt_write8(ts, NVT_SW_RST_SIF, 0xaa);
		nvt_write8(ts, NVT_SW_RST_SIF, 0xaa);
		msleep(1);
		nvt_write8(ts, NVT_CRC_ERR_FLAG, 0xa5);
		if (!nvt_read(ts, NVT_CRC_ERR_FLAG, &after, 1) && after == 0xa5)
			break;
	}
}

static bool nvt_identify(struct yudi_nvt *ts)
{
	u8 wr[7] = { (NVT_CHIP_VER_TRIM & 0x7fu) | 0x80u, 0, 0, 0, 0, 0, 0 };
	u8 id[6] = { 0 };
	int retry;

	nvt_write8(ts, NVT_ENG_RST, 0x5a);
	msleep(11);
	for (retry = 0; retry < 5; retry++) {
		nvt_stop_crc_reboot(ts);
		nvt_bootloader_reset(ts);
		if (nvt_set_page(ts, NVT_CHIP_VER_TRIM))
			continue;
		if (nvt_spi_xfer(ts, wr, NULL, sizeof(wr)))
			continue;
		if (nvt_read(ts, NVT_CHIP_VER_TRIM, id, sizeof(id)))
			continue;
		if (id[3] == 0x32 && id[4] == 0x65 && id[5] == 0x03) {
			dev_info(&ts->spi->dev, "NT36532 identified trim=%*ph\n", 6, id);
			return true;
		}
		msleep(10);
	}
	return false;
}

static bool nvt_parse_image(struct yudi_nvt *ts, const u8 *fw, size_t size)
{
	u32 end, pos;
	unsigned int info = 0, overlay = 0, i;
	bool found_hdr = false;

	if (size < 0x40)
		return false;
	end = nvt_le32(fw);
	if (end < 0x30 || end > size)
		return false;
	ts->cascade_hdr = (fw[0x20] & 0x02) != 0;
	if (ts->cascade_hdr) {
		for (pos = 0x30; pos < end / 2; pos += 0x10)
			info++;
		info++;
	} else {
		for (pos = 0x30; pos < end; pos += 0x10)
			info++;
	}
	if (fw[0x28] & 0x10)
		overlay = fw[0x28] & 0x0f;
	ts->part_count = 2 + info + overlay;
	if (ts->part_count > NVT_MAX_PARTS)
		return false;

	for (i = 0; i < ts->part_count; i++) {
		struct nvt_part *p = &ts->parts[i];

		if (i < 2) {
			p->bin = nvt_le32(fw + 12 * i);
			p->sram = nvt_le32(fw + 12 * i + 4);
			p->size = nvt_le32(fw + 12 * i + 8);
			p->crc = nvt_le32(fw + 0x18 + 4 * i);
		} else {
			if (i < 2 + info) {
				pos = !found_hdr ? (0x30 + 0x10 * (i - 2)) :
				      (ts->cascade_hdr ? end - 0x10 : 0x30 + 0x10 * (i - 2));
			} else {
				pos = ts->parts[1].bin + 0x10 * (i - 2 - info);
			}
			if ((u64)pos + 16 > size)
				return false;
			p->sram = nvt_le32(fw + pos);
			p->size = nvt_le32(fw + pos + 4);
			p->bin = nvt_le32(fw + pos + 8);
			p->crc = nvt_le32(fw + pos + 12);
			if (i < 2 + info && p->bin < end && p->size != 0)
				found_hdr = true;
		}
		if ((u64)p->bin + p->size > size)
			return false;
	}
	return ts->parts[0].size != 0 && ts->parts[1].size != 0;
}

static bool nvt_wait_reset_state(struct yudi_nvt *ts, u8 want, unsigned int polls)
{
	u8 b[5] = { 0 };
	unsigned int i;

	for (i = 0; i <= polls; i++) {
		if (!nvt_read(ts, NVT_EVENT_BUF + EVENT_RESET_COMPLETE, b, sizeof(b)) &&
		    b[0] >= want && b[0] <= RESET_STATE_MAX)
			return true;
		msleep(10);
	}
	return false;
}

static bool nvt_download_firmware(struct yudi_nvt *ts, const u8 *fw, size_t size)
{
	static const u8 clear_reset[6] = { 0 };
	static const u8 crc_cmd[2] = { 0xae, 0x00 };
	unsigned int attempt, i;

	for (attempt = 1; attempt <= 3; attempt++) {
		nvt_stop_crc_reboot(ts);
		nvt_bootloader_reset(ts);
		if (nvt_write3(ts, NVT_ILM_DES, ts->parts[0].sram) ||
		    nvt_write3(ts, NVT_ILM_LEN, ts->parts[0].size) ||
		    nvt_write4(ts, NVT_G_ILM_CRC, ts->parts[0].crc) ||
		    nvt_write3(ts, NVT_DLM_DES, ts->parts[1].sram) ||
		    nvt_write3(ts, NVT_DLM_LEN, ts->parts[1].size) ||
		    nvt_write4(ts, NVT_G_DLM_CRC, ts->parts[1].crc))
			continue;

		if (ts->cascade_hdr && nvt_write8(ts, NVT_TX_AUTO_COPY_EN, 0x56))
			continue;

		for (i = 0; i < ts->part_count; i++) {
			u32 left = ts->parts[i].size;
			u32 sram = ts->parts[i].sram;
			u32 bin = ts->parts[i].bin;

			if (!left)
				continue;
			if ((u64)bin + left + 1 <= size)
				left++;
			while (left) {
				u32 n = min_t(u32, left, NVT_CHUNK);

				if (nvt_write(ts, sram, fw + bin, n))
					goto next_try;
				sram += n;
				bin += n;
				left -= n;
			}
		}

		if (ts->cascade_hdr) {
			u8 busy = 0xff;
			unsigned int wait;

			for (wait = 0; wait < 200 && busy; wait++) {
				if (nvt_read(ts, NVT_TX_AUTO_COPY_EN, &busy, 1))
					goto next_try;
				if (busy)
					msleep(1);
			}
			if (busy)
				continue;
		}

		if (nvt_write(ts, NVT_EVENT_BUF + EVENT_RESET_COMPLETE, clear_reset, sizeof(clear_reset)) ||
		    nvt_write(ts, NVT_EVENT_BUF + EVENT_HOST_CMD, crc_cmd, sizeof(crc_cmd)) ||
		    nvt_write8(ts, NVT_BOOT_RDY, 1))
			continue;

		msleep(5);
		if (nvt_wait_reset_state(ts, RESET_STATE_INIT, 60)) {
			dev_info(&ts->spi->dev, "NT36532 firmware active (attempt %u)\n", attempt);
			return true;
		}
next_try:
		dev_warn(&ts->spi->dev, "NT36532 firmware download attempt %u failed\n", attempt);
	}
	return false;
}

static void nvt_after_boot(struct yudi_nvt *ts)
{
	u8 info[38] = { 0 };
	u8 zero = 0, st = 0xff;
	int i;

	nvt_wait_reset_state(ts, RESET_STATE_REK, 50);
	for (i = 0; i < 4; i++) {
		if (!nvt_read(ts, NVT_EVENT_BUF + EVENT_FW_INFO, info, sizeof(info)) &&
		    (u8)(info[0] + info[1]) == 0xff)
			break;
		info[0] = info[1] = 0;
		msleep(10);
	}
	if ((u8)(info[0] + info[1]) == 0xff) {
		u32 x = ((u32)info[4] << 8) | info[5];
		u32 y = ((u32)info[6] << 8) | info[7];

		if ((x >= 1700 && x <= 1900 && y >= 2700 && y <= 3100) ||
		    (x >= 2700 && x <= 3100 && y >= 1700 && y <= 1900)) {
			x *= 10;
			y *= 10;
		}
		if ((x >= 17000 && x <= 19000 && y >= 27000 && y <= 31000) ||
		    (x >= 27000 && x <= 31000 && y >= 17000 && y <= 19000)) {
			ts->span_x = x;
			ts->span_y = y;
		}
		dev_info(&ts->spi->dev, "NT36532 fw=0x%02x span=%ux%u\n", info[0], ts->span_x, ts->span_y);
	}
	/* Clear EVENT_FW_STATUS handshake so NT36532 does not watchdog-reset ~18 s after boot */
	for (i = 0; i < 20; i++) {
		if (!nvt_write(ts, NVT_EVENT_BUF + EVENT_FW_STATUS, &zero, 1) &&
		    !nvt_read(ts, NVT_EVENT_BUF + EVENT_FW_STATUS, &st, 1) && st == 0)
			break;
		msleep(10);
	}
}

static void nvt_read_and_report(struct yudi_nvt *ts)
{
	u8 pt[NVT_POINT_LEN];
	bool active[NVT_MAX_FINGERS] = { false };
	u32 span_x = ts->span_x > 1 ? ts->span_x : 28800u;
	u32 span_y = ts->span_y > 1 ? ts->span_y : 18000u;
	unsigned int i, count = 0;
	u32 first_x = 0, first_y = 0;
	bool esd = true;

	mutex_lock(&ts->lock);
	if (!ts->running || nvt_read(ts, NVT_EVENT_BUF, pt, sizeof(pt))) {
		mutex_unlock(&ts->lock);
		return;
	}
	for (i = 0; i < 6; i++)
		esd = esd && (pt[i] == 0x77);
	if (esd && ts->fw_buf && ts->fw_size) {
		dev_warn(&ts->spi->dev, "NT36532 ESD recovery -> reloading firmware\n");
		if (nvt_download_firmware(ts, ts->fw_buf, ts->fw_size))
			nvt_after_boot(ts);
		mutex_unlock(&ts->lock);
		return;
	}
	mutex_unlock(&ts->lock);

	for (i = 0; i < NVT_MAX_FINGERS; i++) {
		const u8 *t = pt + 6 * i;
		unsigned int id = t[0] >> 3;
		unsigned int st = t[0] & 7u;
		u32 rx, ry, sx, sy, px, py;

		if (id == 0 || id > NVT_MAX_FINGERS || (st != 1 && st != 2))
			continue;
		rx = ((u32)t[1] << 8) | t[2];
		ry = ((u32)t[3] << 8) | t[4];
		if (!rx && !ry)
			continue;
		if (rx >= span_x)
			rx = span_x - 1;
		if (ry >= span_y)
			ry = span_y - 1;
		if (rot == 4) {
			px = (u32)div_u64((u64)rx * (YUDI_SCREEN_W - 1), span_x - 1);
			py = (u32)div_u64((u64)ry * (YUDI_SCREEN_H - 1), span_y - 1);
		} else {
			/* Verified yudi landscape mapping (gRot=1, matching YudiTouchProbe.cpp) */
			sx = (u32)div_u64((u64)rx * (YUDI_SCREEN_H - 1), span_x - 1);
			sy = (u32)div_u64((u64)ry * (YUDI_SCREEN_W - 1), span_y - 1);
			switch (rot & 3u) {
			case 0: px = sy; py = sx; break;
			case 1: px = sy; py = (YUDI_SCREEN_H - 1) - sx; break;
			case 2: px = (YUDI_SCREEN_W - 1) - sy; py = sx; break;
			default: px = (YUDI_SCREEN_W - 1) - sy; py = (YUDI_SCREEN_H - 1) - sx; break;
			}
		}

		if (count == 0) {
			first_x = px;
			first_y = py;
			if (debug && ts->dbg_count < 32) {
				ts->dbg_count++;
				dev_info(&ts->spi->dev, "touch raw=(%u,%u) -> screen=(%u,%u) rot=%u\n",
					 rx, ry, px, py, rot);
			}
		}
		count++;
		active[id - 1] = true;
		input_mt_slot(ts->input, id - 1);
		input_mt_report_slot_state(ts->input, MT_TOOL_FINGER, true);
		input_report_abs(ts->input, ABS_MT_POSITION_X, px);
		input_report_abs(ts->input, ABS_MT_POSITION_Y, py);
	}

	/* 2-poll lift debounce matching YudiTouchProbe.cpp prevents mid-scan false tip-up */
	if (count == 0) {
		if (!ts->prev_down)
			return;
		if (++ts->zero_streak < 2)
			return;
		ts->prev_down = false;
		ts->zero_streak = 0;
	} else {
		ts->prev_down = true;
		ts->zero_streak = 0;
	}

	for (i = 0; i < NVT_MAX_FINGERS; i++) {
		if (!active[i]) {
			input_mt_slot(ts->input, i);
			input_mt_report_slot_state(ts->input, MT_TOOL_FINGER, false);
		}
	}
	input_report_key(ts->input, BTN_TOUCH, count > 0);
	if (count > 0) {
		input_report_abs(ts->input, ABS_X, first_x);
		input_report_abs(ts->input, ABS_Y, first_y);
	}
	input_mt_sync_frame(ts->input);
	input_sync(ts->input);
}

static irqreturn_t nvt_irq_thread(int irq, void *dev_id)
{
	nvt_read_and_report(dev_id);
	return IRQ_HANDLED;
}

static void nvt_poll_work(struct work_struct *work)
{
	struct yudi_nvt *ts = container_of(work, struct yudi_nvt, poll_work.work);

	nvt_read_and_report(ts);
	if (ts->running)
		schedule_delayed_work(&ts->poll_work, msecs_to_jiffies(10));
}

static int yudi_nvt_probe(struct spi_device *spi)
{
	struct yudi_nvt *ts;
	const struct firmware *fw = NULL;
	int ret;

	spi->mode = SPI_MODE_0;
	spi->bits_per_word = 8;
	if (!spi->max_speed_hz || spi->max_speed_hz > 9600000)
		spi->max_speed_hz = 9600000;
	ret = spi_setup(spi);
	if (ret)
		return ret;

	ts = devm_kzalloc(&spi->dev, sizeof(*ts), GFP_KERNEL);
	if (!ts)
		return -ENOMEM;
	ts->spi = spi;
	ts->span_x = 28800;
	ts->span_y = 18000;
	mutex_init(&ts->lock);
	INIT_DELAYED_WORK(&ts->poll_work, nvt_poll_work);

	ts->tx_buf = devm_kzalloc(&spi->dev, NVT_CHUNK + 8, GFP_KERNEL);
	ts->rx_buf = devm_kzalloc(&spi->dev, NVT_CHUNK + 8, GFP_KERNEL);
	if (!ts->tx_buf || !ts->rx_buf)
		return -ENOMEM;

	if (!nvt_identify(ts)) {
		dev_err(&spi->dev, "NT36532 not responding on SPI4\n");
		return -ENODEV;
	}

	ret = request_firmware(&fw, YUDI_FW_NAME, &spi->dev);
	if (ret) {
		dev_err(&spi->dev, "missing firmware %s (%d)\n", YUDI_FW_NAME, ret);
		return ret;
	}
	if (!nvt_parse_image(ts, fw->data, fw->size) ||
	    !nvt_download_firmware(ts, fw->data, fw->size)) {
		release_firmware(fw);
		return -EIO;
	}
	ts->fw_buf = devm_kmemdup(&spi->dev, fw->data, fw->size, GFP_KERNEL);
	if (ts->fw_buf)
		ts->fw_size = fw->size;
	release_firmware(fw);
	nvt_after_boot(ts);

	ts->input = devm_input_allocate_device(&spi->dev);
	if (!ts->input)
		return -ENOMEM;
	ts->input->name = "Xiaomi Pad 6 Max 14 NT36532 Touchscreen";
	ts->input->id.bustype = BUS_SPI;
	input_set_capability(ts->input, EV_KEY, BTN_TOUCH);
	input_set_abs_params(ts->input, ABS_X, 0, YUDI_SCREEN_W - 1, 0, 0);
	input_set_abs_params(ts->input, ABS_Y, 0, YUDI_SCREEN_H - 1, 0, 0);
	input_set_abs_params(ts->input, ABS_MT_POSITION_X, 0, YUDI_SCREEN_W - 1, 0, 0);
	input_set_abs_params(ts->input, ABS_MT_POSITION_Y, 0, YUDI_SCREEN_H - 1, 0, 0);
	ret = input_mt_init_slots(ts->input, NVT_MAX_FINGERS, INPUT_MT_DIRECT);
	if (ret)
		return ret;
	ret = input_register_device(ts->input);
	if (ret)
		return ret;

	spi_set_drvdata(spi, ts);
	ts->running = true;

	if (spi->irq > 0) {
		ret = devm_request_threaded_irq(&spi->dev, spi->irq, NULL, nvt_irq_thread,
						IRQF_TRIGGER_RISING | IRQF_ONESHOT,
						"yudi-nt36532", ts);
		if (!ret)
			ts->irq_enabled = true;
	}
	/* Always run 10 ms (~100 Hz) polling in addition to IRQ (matches verified macOS touch-poll=1) */
	schedule_delayed_work(&ts->poll_work, msecs_to_jiffies(10));

	dev_info(&spi->dev, "NT36532 ready (%ux%u, irq=%d, poll=10ms, rot=%u)\n",
		 YUDI_SCREEN_W, YUDI_SCREEN_H, ts->irq_enabled ? spi->irq : 0, rot);
	return 0;
}

static void yudi_nvt_remove(struct spi_device *spi)
{
	struct yudi_nvt *ts = spi_get_drvdata(spi);

	ts->running = false;
	cancel_delayed_work_sync(&ts->poll_work);
}

static const struct of_device_id yudi_nvt_of_match[] = {
	{ .compatible = "xiaomi,yudi-nt36532" },
	{ }
};
MODULE_DEVICE_TABLE(of, yudi_nvt_of_match);

static struct spi_driver yudi_nvt_driver = {
	.driver = {
		.name = "yudi_nt36532",
		.of_match_table = yudi_nvt_of_match,
	},
	.probe = yudi_nvt_probe,
	.remove = yudi_nvt_remove,
};
module_spi_driver(yudi_nvt_driver);

MODULE_FIRMWARE(YUDI_FW_NAME);
MODULE_DESCRIPTION("Xiaomi Pad 6 Max 14 (yudi) Novatek NT36532 SPI Touchscreen");
MODULE_LICENSE("Dual BSD/GPL");

`timescale 1ns/1ps

module tb_ring_fifo;
    reg clk = 0;
    reg rst_n = 0;
    reg [1:0] depth_sel = 0;
    reg wr_en = 0;
    reg [7:0] wr_data = 0;
    reg rd_en = 0;
    wire full, almost_full, empty, almost_empty;
    wire [7:0] rd_data;
    wire [5:0] level;

    always #5 clk = ~clk;

    ring_fifo_top dut (
        .clk(clk), .rst_n(rst_n), .depth_sel(depth_sel),
        .wr_en(wr_en), .wr_data(wr_data), .full(full), .almost_full(almost_full),
        .rd_en(rd_en), .rd_data(rd_data), .empty(empty), .almost_empty(almost_empty),
        .level(level)
    );

    integer cycle;
    integer fail;
    integer i;
    integer seen_level;
    task tick;
        begin
            @(posedge clk);
            #1;
            cycle = cycle + 1;
            $display("ROW %0d sel=%0d wr=%0d wd=%02h rd=%0d rdv=%02h full=%0d empty=%0d af=%0d ae=%0d lvl=%0d",
                cycle, depth_sel, wr_en, wr_data, rd_en, rd_data, full, empty, almost_full, almost_empty, level);
        end
    endtask

    task expect_level(input integer exp);
        begin
            if (level !== exp) begin
                $display("FAIL level got=%0d exp=%0d @%0d", level, exp, cycle);
                fail = fail + 1;
            end
        end
    endtask

    // 几乎空先行时序专演（线值与队册一致，按深度档各抽测，禁止串用）：
    //   sel=0 浅环 R08 线=2；sel=1 中环 R16 线=3（主验：水位十逐步出到空）；
    //   sel=2 深环 R32 线=4。
    // 逐拍核对四条契约：
    //   1) 水位 > line 时 almost_empty 必须为假（高水位不得误闪）；
    //   2) 水位 <= line 时 almost_empty 必须为真（到线必亮，含线点）；
    //   3) empty 为真时 almost_empty 必真（空真则几乎空真）；
    //   4) 首次空之前至少有一拍 almost_empty=1 且 empty=0（几乎空先于空）。
    task automatic ae_drain_scn;
        input integer sel;
        input integer line;
        input integer from;
        integer k;
        integer lead;
        integer line_pt;
        begin
            lead = 0;
            line_pt = 0;
            depth_sel = sel[1:0];
            wr_en = 0;
            rd_en = 0;
            wr_data = 0;
            rst_n = 0; tick;
            rst_n = 1; tick;
            $display("AESCEN BEGIN sel=%0d line=%0d from=%0d cyc=%0d", sel, line, from, cycle);

            for (k = 0; k < from; k = k + 1) begin
                wr_en = 1; wr_data = 8'h10 + k[7:0]; tick;
            end
            wr_en = 0; tick;

            for (k = 0; k < from; k = k + 1) begin
                rd_en = 1; tick;
                if (level > line) begin
                    if (almost_empty) begin
                        $display("FAIL AE-GLITCH sel=%0d lvl=%0d line=%0d cyc=%0d",
                            sel, level, line, cycle);
                        fail = fail + 1;
                    end
                end
                if (level <= line) begin
                    if (!almost_empty) begin
                        $display("FAIL AE-MISS sel=%0d lvl=%0d line=%0d cyc=%0d",
                            sel, level, line, cycle);
                        fail = fail + 1;
                    end
                end
                if (empty) begin
                    if (!almost_empty) begin
                        $display("FAIL AE-EMPTY-IMPL sel=%0d cyc=%0d", sel, cycle);
                        fail = fail + 1;
                    end
                    if (lead == 0) begin
                        $display("FAIL AE-NO-LEAD sel=%0d line=%0d cyc=%0d",
                            sel, line, cycle);
                        fail = fail + 1;
                    end
                end else if (almost_empty) begin
                    lead = lead + 1;
                end
                if ((level == line) && almost_empty && !empty)
                    line_pt = line_pt + 1;
            end
            rd_en = 0; tick;

            $display("AESCEN END sel=%0d line=%0d from=%0d lead=%0d linepoint=%0d cyc=%0d",
                sel, line, from, lead, line_pt, cycle);
            if (lead < 1) begin
                $display("FAIL AE-LEAD-TOTAL sel=%0d line=%0d", sel, line);
                fail = fail + 1;
            end
            if (line_pt < 1) begin
                $display("FAIL AE-LINEPOINT sel=%0d line=%0d", sel, line);
                fail = fail + 1;
            end
        end
    endtask

    initial begin
        cycle = 0;
        fail = 0;
        $display("BEGIN ringfifo tb");
        rst_n = 0;
        wr_en = 0; rd_en = 0; wr_data = 0; depth_sel = 0;
        repeat (3) tick;
        rst_n = 1;
        tick;

        // 演阵：空读不得下水
        rd_en = 1; tick; rd_en = 0; expect_level(0);
        if (!empty) begin $display("FAIL empty"); fail = fail + 1; end

        // 入队 5 笔
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'h10 + i; tick;
        end
        wr_en = 0; tick; expect_level(5);

        // 出队 2 笔（读数据晚一拍，只核水位）
        for (i = 0; i < 2; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(3);

        // 填到满（深度 8，当前 3，再写 5）
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'hA0 + i; tick;
        end
        wr_en = 0; tick; expect_level(8);
        if (!full) begin $display("FAIL full"); fail = fail + 1; end
        if (!almost_full) begin $display("FAIL almost_full"); fail = fail + 1; end

        // 满写不得涨水位
        seen_level = level;
        wr_en = 1; wr_data = 8'hFF; tick; wr_en = 0; tick;
        if (level !== seen_level) begin $display("FAIL full-write"); fail = fail + 1; end

        // 同拍读写（满态）：读出腾位后写口可入，水位仍满
        wr_en = 1; wr_data = 8'h55; rd_en = 1; tick;
        wr_en = 0; rd_en = 0; tick;
        expect_level(8);
        if (!full) begin $display("FAIL full after concurrent"); fail = fail + 1; end

        // 复位清零
        rst_n = 0; tick; rst_n = 1; tick; expect_level(0);

        // 深度 16 简测
        depth_sel = 2'd1;
        for (i = 0; i < 10; i = i + 1) begin
            wr_en = 1; wr_data = i[7:0]; tick;
        end
        wr_en = 0; tick; expect_level(10);
        // 水位十时几乎空应灭
        if (almost_empty) begin $display("FAIL almost_empty should be low"); fail = fail + 1; end

        // 交错：写 4 读 4，水位回落仍为十
        for (i = 0; i < 4; i = i + 1) begin
            wr_en = 1; wr_data = 8'h30 + i; tick; wr_en = 0; tick;
            rd_en = 1; tick; rd_en = 0; tick;
        end
        expect_level(10);

        // 出到几乎空线附近（水位 3）
        for (i = 0; i < 7; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(3);
        if (!almost_empty) begin $display("FAIL almost_empty"); fail = fail + 1; end

        // 深度 32：连续 20 写入队
        rst_n = 0; tick; rst_n = 1; tick;
        depth_sel = 2'd2;
        for (i = 0; i < 20; i = i + 1) begin
            wr_en = 1; wr_data = 8'h40 + i; tick;
        end
        wr_en = 0; tick; expect_level(20);

        // 出 8 笔
        for (i = 0; i < 8; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(12);

        // ===== 几乎空先行时序专演：三档线值各抽测，互不串用 =====
        // 浅环 R08：深度 8、几乎空线 2，水位八逐步出到空
        ae_drain_scn(0, 2, 8);
        // 深环 R32：深度 32、几乎空线 4，水位二十逐步出到空（切档抽测不冲中环结论）
        ae_drain_scn(2, 4, 20);
        // 中环 R16（主验）：深度 16、几乎空线 3，水位十逐步出到空，
        // 须在空为真前至少有一拍「几乎空且非空」，且水位三当拍必亮
        ae_drain_scn(1, 3, 10);

        if (fail == 0) $display("PASS all");
        else $display("FAIL count=%0d", fail);
        $display("END ringfifo tb");
        $finish;
    end
endmodule

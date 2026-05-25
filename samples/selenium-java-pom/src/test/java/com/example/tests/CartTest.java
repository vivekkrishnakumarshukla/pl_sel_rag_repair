package com.example.tests;

import com.example.pages.LoginPage;
import com.example.pages.InventoryPage;
import org.testng.Assert;
import org.testng.annotations.Test;

public class CartTest extends BaseTest {

    @Test
    public void userCanAddBackpackToCart() {
        LoginPage loginPage = new LoginPage(driver);
        InventoryPage inventoryPage = new InventoryPage(driver);

        loginPage.open(baseUrl);
        loginPage.login(testData.get("users.valid.username"), testData.get("users.valid.password"));
        inventoryPage.addBackpackToCart();

        Assert.assertEquals(inventoryPage.getCartCount(), "1");
    }
}
